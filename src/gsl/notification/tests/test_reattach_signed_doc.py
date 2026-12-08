import io
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from pikepdf import Page, Pdf

from dn.sync.models import Dotation
from gsl.core.tests.factories import CollegueFactory
from gsl.notification.models import UploadedDocument
from gsl.notification.qr.codec import (
    RENDER_SCALE,
    QrPayload,
    build_payload,
    decode_per_page,
    parse_payload,
)
from gsl.notification.qr.reattach import (
    DecodeStarted,
    DocumentAttached,
    DocumentMatched,
    MatchFailed,
    PageDecoded,
    extract_documents,
    reattach_signed_docs,
    replace_documents,
)
from gsl.notification.tests.factories import (
    LettreEtArreteSignesFactory,
    LettreNotificationFactory,
    LettreRefusFactory,
    ModeleLettreNotificationFactory,
    ModeleLettreRefusFactory,
)
from gsl.notification.utils import generate_pdf_for_generated_document
from gsl.programmation.tests.factories import DetrEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import EnveloppeProjet
from gsl.projet.tests.factories import EnveloppeProjetFactory


@pytest.fixture(autouse=True)
def _mock_logo():
    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked_base64"):
        yield


def _lettres_et_arretes_signes():
    return UploadedDocument.objects.filter(
        type=UploadedDocument.Type.LETTRE_ET_ARRETE_SIGNES
    )


def _lettres_refus_signees():
    return UploadedDocument.objects.filter(
        type=UploadedDocument.Type.LETTRE_REFUS_SIGNEE
    )


def _build_pdf_for_enveloppe_projet(ds_number, dotation=None, content_blocks=200):
    """Create a programmed dotation (with given ds_number) and return
    (enveloppe projet, pdf bytes generated for it)."""
    kwargs = {"projet__dossier_ds__ds_number": ds_number}
    if dotation is not None:
        kwargs["dotation"] = dotation
    enveloppe_projet = EnveloppeProjetFactory(status=ProjetStatus.ACCEPTED, **kwargs)
    modele = ModeleLettreNotificationFactory(
        dotation=enveloppe_projet.dotation,
        perimetre=enveloppe_projet.projet.dossier_ds.perimetre,
    )
    document = LettreNotificationFactory(
        enveloppe_projet=enveloppe_projet,
        modele=modele,
        content="<p>" + ("Contenu de test. " * content_blocks) + "</p>",
    )
    return enveloppe_projet, document, generate_pdf_for_generated_document(document)


def _concatenate(pdf_bytes_list, tmp_path, name="scan.pdf", shuffle=None):
    """Concatenate provided PDF byte-strings into a single PDF on disk."""
    merged = Pdf.new()
    sources = []
    try:
        pages = []
        for raw in pdf_bytes_list:
            src = Pdf.open(io.BytesIO(raw))
            sources.append(src)
            for page in src.pages:
                pages.append(page)
        if shuffle is not None:
            pages = [pages[i] for i in shuffle]
        for page in pages:
            merged.pages.append(page)
        out_path = tmp_path / name
        merged.save(str(out_path))
        return out_path
    finally:
        for s in sources:
            s.close()


@pytest.mark.django_db
def test_happy_path_splits_two_groups(tmp_path):
    user = CollegueFactory(email="op@example.com")

    enveloppe_projet1, _, pdf1 = _build_pdf_for_enveloppe_projet(ds_number=1111111)
    enveloppe_projet2, _, pdf2 = _build_pdf_for_enveloppe_projet(ds_number=2222222)

    pages_1 = len(Pdf.open(io.BytesIO(pdf1)).pages)
    pages_2 = len(Pdf.open(io.BytesIO(pdf2)).pages)

    total = pages_1 + pages_2
    # Reverse-shuffle: put the second dotation's pages first.
    shuffle = list(range(pages_1, total)) + list(range(0, pages_1))
    scan = _concatenate([pdf1, pdf2], tmp_path, shuffle=shuffle)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    doc1 = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet1)
    doc2 = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet2)
    assert f"enveloppe_projet_{enveloppe_projet1.id}/" in doc1.file.name
    assert f"enveloppe_projet_{enveloppe_projet2.id}/" in doc2.file.name

    # Each stored group should hold exactly the pages that belonged to its
    # dotation, even though the scan was shuffled. We don't decode QRs here
    # because the command strips them before storage.
    with doc1.file.open("rb") as fh:
        assert len(Pdf.open(io.BytesIO(fh.read())).pages) == pages_1
    with doc2.file.open("rb") as fh:
        assert len(Pdf.open(io.BytesIO(fh.read())).pages) == pages_2


def _build_refus_pdf_for_enveloppe_projet(ds_number, dotation=None, content_blocks=200):
    """Same as `_build_pdf_for_enveloppe_projet`, but for a lettre de refus ou classement
    sans suite (QR document_type="refus") instead of a lettre de notification."""
    kwargs = {"projet__dossier_ds__ds_number": ds_number}
    if dotation is not None:
        kwargs["dotation"] = dotation
    enveloppe_projet = EnveloppeProjetFactory(status=ProjetStatus.ACCEPTED, **kwargs)
    modele = ModeleLettreRefusFactory(
        dotation=enveloppe_projet.dotation,
        perimetre=enveloppe_projet.projet.dossier_ds.perimetre,
    )
    document = LettreRefusFactory(
        enveloppe_projet=enveloppe_projet,
        modele=modele,
        content="<p>" + ("Contenu de refus. " * content_blocks) + "</p>",
    )
    return enveloppe_projet, document, generate_pdf_for_generated_document(document)


@pytest.mark.django_db
def test_happy_path_attaches_lettre_refus_signee(tmp_path):
    """A scan of a signed lettre de refus (QR document_type="refus") must be
    attached as a lettre de refus signée, not a lettre et arrêté signés."""
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_refus_pdf_for_enveloppe_projet(
        ds_number=7777777
    )

    scan = tmp_path / "scan.pdf"
    scan.write_bytes(pdf_bytes)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    enveloppe_projet.refresh_from_db()
    doc = _lettres_refus_signees().get(enveloppe_projet=enveloppe_projet)
    assert f"enveloppe_projet_{enveloppe_projet.id}/" in doc.file.name
    assert "lettre-refus-signee" in doc.file.name
    assert (
        not _lettres_et_arretes_signes()
        .filter(enveloppe_projet=enveloppe_projet)
        .exists()
    )


@pytest.mark.django_db
def test_mixed_lettre_et_arrete_and_refus_pages_attach_independently(tmp_path):
    """A single scan carrying both lettre/arrêté pages and refus pages for the
    *same* (ds_number, dotation) must produce two separate documents, with no
    page ever crossing over into the wrong PDF."""
    user = CollegueFactory(email="op@example.com")

    enveloppe_projet, lettre_document, lettre_pdf = _build_pdf_for_enveloppe_projet(
        ds_number=8888887
    )
    modele_refus = ModeleLettreRefusFactory(
        dotation=enveloppe_projet.dotation,
        perimetre=enveloppe_projet.projet.dossier_ds.perimetre,
    )
    refus_document = LettreRefusFactory(
        enveloppe_projet=enveloppe_projet,
        modele=modele_refus,
        content="<p>" + ("Contenu de refus. " * 200) + "</p>",
    )
    refus_pdf = generate_pdf_for_generated_document(refus_document)

    lettre_pages = len(Pdf.open(io.BytesIO(lettre_pdf)).pages)
    refus_pages = len(Pdf.open(io.BytesIO(refus_pdf)).pages)

    scan = _concatenate([lettre_pdf, refus_pdf], tmp_path)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    enveloppe_projet.refresh_from_db()
    lettre_doc = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    refus_doc = _lettres_refus_signees().get(enveloppe_projet=enveloppe_projet)

    with lettre_doc.file.open("rb") as fh:
        assert len(Pdf.open(io.BytesIO(fh.read())).pages) == lettre_pages
    with refus_doc.file.open("rb") as fh:
        assert len(Pdf.open(io.BytesIO(fh.read())).pages) == refus_pages


def _decode_pdf_bytes(raw: bytes) -> list[QrPayload | None]:
    import pypdfium2 as pdfium
    import zxingcpp

    pdf = pdfium.PdfDocument(raw)
    try:
        out = []
        for page in pdf:
            image = page.render(scale=200 / 72).to_pil()
            found = None
            for r in zxingcpp.read_barcodes(image):
                found = parse_payload(r.text)
                if found:
                    break
            out.append(found)
        return out
    finally:
        pdf.close()


@pytest.mark.django_db
def test_event_stream_emits_per_page_decode_events(tmp_path):
    """`reattach_signed_docs` should emit DecodeStarted, then a
    PageDecoded per page, then DocumentAttached/MatchFailed
    per document — in that order."""
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(
        ds_number=6666666, content_blocks=1000
    )
    valid_page_count = len(Pdf.open(io.BytesIO(pdf_bytes)).pages)
    assert valid_page_count >= 2, (
        f"test assumes a multi-page generated PDF, got {valid_page_count}"
    )

    # Append a blank (unreadable) page to the valid scan.
    merged = Pdf.new()
    src = Pdf.open(io.BytesIO(pdf_bytes))
    try:
        for page in src.pages:
            merged.pages.append(page)
        merged.add_blank_page(page_size=(595, 842))
        scan = tmp_path / "scan_with_blank.pdf"
        merged.save(str(scan))
    finally:
        src.close()

    total_pages = valid_page_count + 1
    pdfs = [ContentFile(scan.read_bytes(), name=scan.name)]
    events = list(reattach_signed_docs(pdfs, user, EnveloppeProjet.objects.all()))

    assert events[0] == DecodeStarted(total_pages=total_pages)

    per_page_events = events[1 : 1 + total_pages]
    # Each page event carries the name of the file it was decoded from.
    expected_per_page = [
        PageDecoded(scan_page=i, qr_found=True, file=scan.name)
        for i in range(1, valid_page_count + 1)
    ]
    expected_per_page.append(
        PageDecoded(scan_page=total_pages, qr_found=False, file=scan.name)
    )
    assert per_page_events == expected_per_page

    assert len(events) == 1 + total_pages + 1
    assert isinstance(events[-1], DocumentAttached)


@pytest.mark.django_db
def test_unreadable_page_is_skipped(tmp_path):
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=3333333)

    # Append a blank page to a scan that otherwise covers a single group.
    merged = Pdf.new()
    src = Pdf.open(io.BytesIO(pdf_bytes))
    try:
        for page in src.pages:
            merged.pages.append(page)
        merged.add_blank_page(page_size=(595, 842))
        scan = tmp_path / "scan_with_blank.pdf"
        merged.save(str(scan))
    finally:
        src.close()

    blank_page_idx = len(Pdf.open(str(scan)).pages)  # 1-based

    with pytest.raises(CommandError) as exc:
        call_command("reattach_signed_doc", str(scan), "--user", user.email)

    assert str(blank_page_idx) in str(exc.value) or "unreadable" in str(exc.value)
    # The valid group is still committed despite the blank page.
    assert (
        _lettres_et_arretes_signes().filter(enveloppe_projet=enveloppe_projet).exists()
    )


@pytest.mark.django_db
def test_unknown_ds_number_is_skipped(tmp_path):
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=4444444)
    dotation = enveloppe_projet.dotation
    ds_number = enveloppe_projet.projet.dossier_ds.ds_number

    # Persist a copy of the PDF, then drop the PP so lookup fails.
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(pdf_bytes)

    enveloppe_projet.delete()

    with pytest.raises(CommandError) as exc:
        call_command("reattach_signed_doc", str(scan), "--user", user.email)

    msg = str(exc.value)
    assert str(ds_number) in msg
    assert dotation in msg
    assert _lettres_et_arretes_signes().count() == 0


@pytest.mark.django_db
def test_replaces_existing_lettre_et_arrete_signes(tmp_path):
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=5555555)

    pre = LettreEtArreteSignesFactory(
        enveloppe_projet=enveloppe_projet,
        file=SimpleUploadedFile(
            "old.pdf", b"old-content", content_type="application/pdf"
        ),
    )
    pre_id = pre.id

    scan = tmp_path / "scan.pdf"
    scan.write_bytes(pdf_bytes)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    docs = _lettres_et_arretes_signes().filter(enveloppe_projet=enveloppe_projet)
    assert docs.count() == 1
    new_doc = docs.get()
    assert new_doc.id != pre_id
    assert f"enveloppe_projet_{enveloppe_projet.id}/" in new_doc.file.name
    with new_doc.file.open("rb") as fh:
        new_content = fh.read()
    assert new_content != b"old-content"


def _paint_grey_background(pdf_bytes: bytes, rgb: tuple[float, float, float]) -> bytes:
    """Return a copy of `pdf_bytes` with a solid colour painted behind every page.

    Used as a stand-in for real scan paper texture: a uniform off-white tint
    that the masking code should sample and reproduce inside the QR area.
    """
    pdf = Pdf.open(io.BytesIO(pdf_bytes))
    try:
        r, g, b = rgb
        for page in pdf.pages:
            mb = page.MediaBox
            x0, y0 = float(mb[0]), float(mb[1])
            w = float(mb[2]) - x0
            h = float(mb[3]) - y0
            background = (
                f"q {r:.3f} {g:.3f} {b:.3f} rg "
                f"{x0:.3f} {y0:.3f} {w:.3f} {h:.3f} re f Q\n"
            ).encode("ascii")
            Page(page).contents_add(background, prepend=True)
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()
    finally:
        pdf.close()


@pytest.mark.django_db
def test_qr_mask_blends_in_with_surrounding_texture(tmp_path):
    """Patch over the QR should sample the page background, not paint white."""
    import pypdfium2 as pdfium
    from PIL import ImageStat

    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=9999991)

    # Tint every page with a uniform off-white so the swatch picker has a
    # non-white target to reproduce inside the QR area.
    tinted = _paint_grey_background(pdf_bytes, (0.78, 0.80, 0.82))
    scan = tmp_path / "scan_tinted.pdf"
    scan.write_bytes(tinted)

    # Locate the QR (in pixel space at the same scale we render at) before it
    # is masked, so we know exactly where to look in the stored PDF.
    hits = decode_per_page(tinted)
    hit = next(h for h in hits if h is not None)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    doc = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    with doc.file.open("rb") as fh:
        stored_bytes = fh.read()

    stored_pdf = pdfium.PdfDocument(stored_bytes)
    try:
        rendered = stored_pdf[0].render(scale=RENDER_SCALE).to_pil().convert("RGB")
    finally:
        stored_pdf.close()

    x, y, w, h = (int(round(v)) for v in hit.bbox)
    inset = max(2, min(w, h) // 6)
    qr_area = rendered.crop((x + inset, y + inset, x + w - inset, y + h - inset))
    total_pixels = qr_area.width * qr_area.height
    counts = qr_area.getcolors(maxcolors=total_pixels) or []
    white_pixels = sum(count for count, pixel in counts if pixel == (255, 255, 255))
    mean = ImageStat.Stat(qr_area).mean

    assert white_pixels < total_pixels // 2, (
        "QR area looks like a white redaction patch, not blended texture: "
        f"{white_pixels}/{total_pixels} pure-white pixels (mean={mean})"
    )
    assert max(mean) < 250, (
        f"QR area is ~white (mean={mean}); patch did not pick up the tint"
    )

    # Sanity: a point well outside the QR should still carry the original tint
    # (i.e. the patch did not paint over the rest of the page).
    far_x, far_y = max(0, x - 60), max(0, y - 60)
    surround = rendered.getpixel((far_x, far_y))
    assert max(surround) < 250, (
        f"Surrounding background was unexpectedly clobbered: {surround}"
    )


@pytest.mark.django_db
def test_qr_is_removed_from_stored_pdf(tmp_path):
    """The command must strip QRs before storing — end-users never see them."""
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=8888888)

    # Sanity: the generated (pre-masking) PDF carries decodable QRs.
    pre_decoded = _decode_pdf_bytes(pdf_bytes)
    assert any(p is not None for p in pre_decoded), (
        "generated PDF should carry QRs before reattachment"
    )

    scan = tmp_path / "scan.pdf"
    scan.write_bytes(pdf_bytes)

    call_command("reattach_signed_doc", str(scan), "--user", user.email)

    doc = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    with doc.file.open("rb") as fh:
        stored_decoded = _decode_pdf_bytes(fh.read())

    assert stored_decoded, "stored PDF should have at least one page"
    assert all(p is None for p in stored_decoded), (
        f"expected no GSL QR in stored PDF, found: {stored_decoded}"
    )


@pytest.mark.django_db
def test_qr_is_kept_when_remove_qr_code_is_false():
    """With remove_qr_code=False, the stored PDF keeps its decodable QRs."""
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=9999999)

    # Sanity: the generated (pre-masking) PDF carries decodable QRs.
    pre_decoded = _decode_pdf_bytes(pdf_bytes)
    assert any(p is not None for p in pre_decoded), (
        "generated PDF should carry QRs before reattachment"
    )

    pdfs = [ContentFile(pdf_bytes)]
    all_enveloppe_projets = EnveloppeProjet.objects.all()
    list(reattach_signed_docs(pdfs, user, all_enveloppe_projets, remove_qr_code=False))

    doc = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    with doc.file.open("rb") as fh:
        stored_decoded = _decode_pdf_bytes(fh.read())

    assert stored_decoded, "stored PDF should have at least one page"
    assert any(p is not None for p in stored_decoded), (
        f"expected GSL QR to remain in stored PDF, found: {stored_decoded}"
    )


@pytest.mark.django_db
def test_reimport_same_scan_filename_keeps_new_file(
    django_capture_on_commit_callbacks,
):
    """Re-importing the *same* scan filename (so the storage key collides) must
    keep the freshly-written file, not delete it.

    The old `_replace_lettre_et_arrete` deleted the old file twice: once via the
    `post_delete` signal, then again with a redundant `transaction.on_commit`
    callback. Because the storage key is deterministic for the same scan stem
    and `file_overwrite=True`, the second import wrote the new PDF to the same
    key the old file used — and the `on_commit` delete then removed that
    freshly-written file. This test forces `on_commit` callbacks to run so it
    fails on the old code and passes after the fix.
    """
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=9999992)

    pdfs = [ContentFile(pdf_bytes)]
    all_enveloppe_projets = EnveloppeProjet.objects.all()

    # 1st import: QR removed.
    list(reattach_signed_docs(pdfs, user, all_enveloppe_projets, remove_qr_code=True))

    # 2nd import: same scan stem (colliding storage key), QR kept. Forcing the
    # on_commit callbacks to run reproduces the bug on FileSystemStorage.
    with django_capture_on_commit_callbacks(execute=True):
        list(
            reattach_signed_docs(
                pdfs, user, all_enveloppe_projets, remove_qr_code=False
            )
        )

    doc = _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    assert doc.file.storage.exists(doc.file.name), (
        "freshly-written file was deleted after re-import with a colliding key"
    )
    with doc.file.open("rb") as fh:
        stored_decoded = _decode_pdf_bytes(fh.read())

    assert stored_decoded, "stored PDF should have at least one page"
    assert any(p is not None for p in stored_decoded), (
        f"expected GSL QR to remain in re-imported stored PDF, found: {stored_decoded}"
    )


@pytest.mark.django_db
def test_extracting_writes_nothing_and_can_be_replayed():
    user = CollegueFactory(email="op@example.com")
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(ds_number=7777771)
    pdfs = [ContentFile(pdf_bytes)]
    all_enveloppe_projets = EnveloppeProjet.objects.all()

    def extract():
        return [
            event.document
            for event in extract_documents(pdfs, all_enveloppe_projets)
            if isinstance(event, DocumentMatched)
        ]

    documents = extract()

    assert [document.enveloppe_projet_id for document in documents] == [
        enveloppe_projet.id
    ]
    assert extract() == documents
    assert (
        not _lettres_et_arretes_signes()
        .filter(enveloppe_projet=enveloppe_projet)
        .exists()
    )

    attached = list(replace_documents(documents, pdfs, user))
    assert [event.document for event in attached] == documents
    assert (
        _lettres_et_arretes_signes().filter(enveloppe_projet=enveloppe_projet).count()
        == 1
    )
    assert [event.stored for event in attached] == [
        _lettres_et_arretes_signes().get(enveloppe_projet=enveloppe_projet)
    ]


# --- Several campagnes of one projet ------------------------------------------


@pytest.mark.django_db
def test_annee_in_qr_picks_the_matching_campagne():
    enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(
        ds_number=6666661, dotation=Dotation.DETR
    )
    _other_campagne(enveloppe_projet, status=ProjetStatus.ACCEPTED)

    events = list(
        extract_documents([ContentFile(pdf_bytes)], EnveloppeProjet.objects.all())
    )

    assert _matched_ids(events) == [enveloppe_projet.id]


@pytest.mark.django_db
def test_legacy_qr_attaches_the_only_enveloppe_projet_with_a_fitting_status():
    with patch("gsl.notification.utils.build_payload", _legacy_build_payload):
        enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(
            ds_number=6666662, dotation=Dotation.DETR
        )
    _other_campagne(enveloppe_projet, status=ProjetStatus.REFUSED)

    events = list(
        extract_documents([ContentFile(pdf_bytes)], EnveloppeProjet.objects.all())
    )

    assert _matched_ids(events) == [enveloppe_projet.id]


@pytest.mark.django_db
def test_legacy_qr_fails_when_several_enveloppe_projets_fit():
    with patch("gsl.notification.utils.build_payload", _legacy_build_payload):
        enveloppe_projet, _, pdf_bytes = _build_pdf_for_enveloppe_projet(
            ds_number=6666663, dotation=Dotation.DETR
        )
    _other_campagne(enveloppe_projet, status=ProjetStatus.ACCEPTED)

    events = list(
        extract_documents([ContentFile(pdf_bytes)], EnveloppeProjet.objects.all())
    )

    assert _matched_ids(events) == []
    failures = [event for event in events if isinstance(event, MatchFailed)]
    assert len(failures) == 1
    assert failures[0].declared.annee is None
    assert "Plusieurs projets programmés" in failures[0].error


def _other_campagne(enveloppe_projet, status):
    """Program the same projet and dotation on the previous year's enveloppe."""
    enveloppe = DetrEnveloppeFactory(
        perimetre=enveloppe_projet.enveloppe.perimetre,
        annee=enveloppe_projet.enveloppe.annee - 1,
    )
    return EnveloppeProjetFactory(
        projet=enveloppe_projet.projet,
        enveloppe=enveloppe,
        dotation=Dotation.DETR,
        status=status,
    )


def _legacy_build_payload(ds_number, annee, dotation, document_type, page):
    """The GSL1 payload documents carried before the year was encoded."""
    return build_payload(ds_number, annee, dotation, document_type, page).replace(
        f"GSL2:{ds_number}:{annee}:", f"GSL1:{ds_number}:"
    )


def _matched_ids(events):
    return [
        event.document.enveloppe_projet_id
        for event in events
        if isinstance(event, DocumentMatched)
    ]
