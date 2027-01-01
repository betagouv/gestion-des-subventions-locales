import base64
import io
import mimetypes
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

import requests
from bs4 import BeautifulSoup, NavigableString
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.files import File
from django.db.models.fields.files import FieldFile
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.safestring import mark_safe
from django_weasyprint.utils import DjangoURLFetcher
from num2words import num2words
from pikepdf import Pdf
from weasyprint import HTML

from dn.sync.models import Dotation, FormeJuridique
from gsl.core.models import Commune, Perimetre
from gsl.core.templatetags.gsl_filters import euro, percent
from gsl.historique.models import ProjetAction
from gsl.notification.models import (
    GeneratedDocument,
)
from gsl.notification.qr.codec import build_payload, generate_qr_png_data_uri
from gsl.projet.models import EnveloppeProjet
from gsl.projet.utils.utils import merge_pdf_bytes


def get_nested_attribute(obj, attribute_path):
    """
    Récupère un attribut imbriqué en utilisant la notation en points.
    Par exemple: get_nested_attribute(enveloppe_projet, "dossier_ds.date_achevement")
    Retourne None si un intermédiaire est None ou si une relation inverse n'existe pas.
    """
    attributes = attribute_path.split(".")
    current_obj = obj
    for attr in attributes:
        if current_obj is None:
            return None
        try:
            current_obj = getattr(current_obj, attr)
        except ObjectDoesNotExist:
            return None
    return current_obj


class MentionType(Enum):
    STRING = "string"
    EURO = "euro"
    EURO_LETTRES = "euro_lettres"
    PERCENT = "percent"
    DATE = "date"
    DATE_NOW = "date_now"
    TEXT_ONLY = "text_only"


@dataclass(frozen=True)
class Mention:
    key: str
    label: str
    source: str | Callable[[EnveloppeProjet], object]
    type: MentionType = MentionType.STRING

    def get_value(self, enveloppe_projet: EnveloppeProjet) -> str:
        return self._format_value(enveloppe_projet).strip()

    def _format_value(self, enveloppe_projet: EnveloppeProjet) -> str:
        if self.type == MentionType.DATE_NOW:
            return timezone.now().strftime("%d/%m/%Y")
        if callable(self.source):
            value = self.source(enveloppe_projet)
        else:
            value = get_nested_attribute(enveloppe_projet, self.source)
        match self.type:
            case MentionType.EURO:
                return euro(value, 2) if value is not None else "N/A"
            case MentionType.EURO_LETTRES:
                if value is None:
                    return "N/A"
                amount_in_words = num2words(
                    value, lang="fr", to="currency", currency="EUR"
                )
                return amount_in_words.removesuffix(" et zéro centimes")
            case MentionType.PERCENT:
                return percent(value, 2) if value is not None else "N/A"
            case MentionType.DATE:
                return value.strftime("%d/%m/%Y") if value else "N/A"
            case MentionType.TEXT_ONLY:
                return BeautifulSoup(value, "html.parser").get_text() if value else ""
            case _:
                return str(value) if value is not None else ""


def porteur_civilite_longue(enveloppe_projet: EnveloppeProjet) -> str:
    civilite = enveloppe_projet.dossier_ds.porteur_de_projet_civilite
    if civilite == "M.":
        return "Monsieur"
    if civilite == "Mme":
        return "Madame"
    return ""


def porteur_fonction(enveloppe_projet: EnveloppeProjet) -> str:
    fonction = enveloppe_projet.dossier_ds.porteur_de_projet_fonction
    return "Président" if fonction == "Président de l'EPCI" else fonction


def formule_appel(enveloppe_projet: EnveloppeProjet) -> str:
    civilite = porteur_civilite_longue(enveloppe_projet)
    return f"{civilite} le {porteur_fonction(enveloppe_projet)}"


def de_nom_commune(nom: str) -> str:
    """
    >>> de_nom_commune("Barran")
    'de Barran'
    >>> de_nom_commune("Aure")
    "d'Aure"
    >>> de_nom_commune("Écromagny")
    "d'Écromagny"
    >>> de_nom_commune("Hagetmau")
    "d'Hagetmau"
    >>> de_nom_commune("Le Cailar")
    'du Cailar'
    >>> de_nom_commune("Les Cresnays")
    'des Cresnays'
    >>> de_nom_commune("La Neuville-sur-Essonne")
    'de La Neuville-sur-Essonne'
    >>> de_nom_commune("L'Épine-aux-Bois")
    "de L'Épine-aux-Bois"
    """
    for article, contraction in (("Le ", "du "), ("Les ", "des ")):
        if nom.startswith(article):
            return contraction + nom.removeprefix(article)
    if starts_with_vowel_or_h(nom):
        return f"d'{nom}"
    return f"de {nom}"


def starts_with_vowel_or_h(text: str) -> bool:
    first_letter = unicodedata.normalize("NFD", text)[:1].upper()
    return first_letter != "" and first_letter in "AEIOUH"


def avec_preposition(preposition: str, forme_juridique: str | None, nom: str) -> str:
    """
    >>> avec_preposition("de", FormeJuridique.COMMUNE, "commune d'Aure")
    "de la commune d'Aure"
    >>> avec_preposition("à", FormeJuridique.COMMUNE, "commune d'Aure")
    "à la commune d'Aure"
    >>> avec_preposition("de", FormeJuridique.SIVOM, "SIVOM DI MIZANA")
    'du SIVOM DI MIZANA'
    >>> avec_preposition("à", FormeJuridique.SIVOM, "SIVOM DI MIZANA")
    'au SIVOM DI MIZANA'
    >>> avec_preposition(
    ...     "de", FormeJuridique.COMMUNAUTE_D_AGGLOMERATION, "AGGLOMERATION DU GRAND AUCH"
    ... )
    "de l'AGGLOMERATION DU GRAND AUCH"
    >>> avec_preposition("à", "7364", "CENTRE HOSPITALIER D AUCH")
    'à CENTRE HOSPITALIER D AUCH'
    """
    if forme_juridique not in FormeJuridique.COLLECTIVITES:
        return f"{preposition} {nom}"
    if starts_with_vowel_or_h(nom):
        return f"{preposition} l'{nom}"
    if forme_juridique in FormeJuridique.FEMININES:
        return f"{preposition} la {nom}"
    contraction = "du" if preposition == "de" else "au"
    return f"{contraction} {nom}"


def commune_beneficiaire(enveloppe_projet: EnveloppeProjet) -> Commune | None:
    demandeur = enveloppe_projet.dossier_ds.ds_demandeur
    if demandeur is None or demandeur.forme_juridique_id != FormeJuridique.COMMUNE:
        return None
    return demandeur.address.commune if demandeur.address else None


def nom_beneficiaire(enveloppe_projet: EnveloppeProjet) -> str:
    commune = commune_beneficiaire(enveloppe_projet)
    if commune:
        return f"commune {de_nom_commune(commune.name)}"
    demandeur = enveloppe_projet.dossier_ds.ds_demandeur
    return str(demandeur) if demandeur else ""


def porteur_qualite(enveloppe_projet: EnveloppeProjet) -> str:
    fonction = porteur_fonction(enveloppe_projet)
    commune = commune_beneficiaire(enveloppe_projet)
    if commune:
        return f"{fonction} {de_nom_commune(commune.name)}"
    return f"{fonction} {de_nom_beneficiaire(enveloppe_projet)}"


def nom_beneficiaire_avec_preposition(
    preposition: str, enveloppe_projet: EnveloppeProjet
) -> str:
    nom = nom_beneficiaire(enveloppe_projet)
    if not nom:
        return ""
    forme_juridique = enveloppe_projet.dossier_ds.ds_demandeur.forme_juridique_id
    return avec_preposition(preposition, forme_juridique, nom)


def de_nom_beneficiaire(enveloppe_projet: EnveloppeProjet) -> str:
    return nom_beneficiaire_avec_preposition("de", enveloppe_projet)


def a_nom_beneficiaire(enveloppe_projet: EnveloppeProjet) -> str:
    return nom_beneficiaire_avec_preposition("à", enveloppe_projet)


MENTIONS = [
    Mention("numero-dossier", "Numéro DN du dossier", "dossier_ds.ds_number"),
    Mention(
        "date-depot",
        "Date de dépôt du dossier",
        "dossier_ds.ds_date_depot",
        MentionType.DATE,
    ),
    Mention("nom-beneficiaire", "Nom du bénéficiaire", nom_beneficiaire),
    Mention(
        "de-nom-beneficiaire",
        "Nom du bénéficiaire précédé de « de »",
        de_nom_beneficiaire,
    ),
    Mention(
        "a-nom-beneficiaire",
        "Nom du bénéficiaire précédé de « à »",
        a_nom_beneficiaire,
    ),
    Mention(
        "siret-beneficiaire", "SIRET du bénéficiaire", "dossier_ds.ds_demandeur.siret"
    ),
    Mention("projet-intitule", "Intitulé du projet", "dossier_ds.projet_intitule"),
    Mention(
        "nom-departement", "Nom du département", "projet.perimetre.departement.name"
    ),
    Mention(
        "cout-total",
        "Coût total de l'opération",
        "dossier_ds.finance_cout_total",
        MentionType.EURO,
    ),
    Mention("assiette", "Assiette", "assiette", MentionType.EURO),
    Mention(
        "montant-subvention",
        "Montant accordé",
        "montant",
        MentionType.EURO,
    ),
    Mention(
        "montant-subvention-lettres",
        "Montant accordé (toutes lettres)",
        "montant",
        MentionType.EURO_LETTRES,
    ),
    Mention(
        "taux-subvention", "Taux de subvention", "taux_retenu", MentionType.PERCENT
    ),
    Mention("numero-ej", "Numéro d'engagement juridique (EJ)", "ej"),
    Mention("campagne", "Campagne", "enveloppe.annee"),
    Mention(
        "date-commencement",
        "Date de commencement",
        "dossier_ds.date_debut",
        MentionType.DATE,
    ),
    Mention(
        "date-achevement",
        "Date d'achèvement",
        "dossier_ds.date_achevement",
        MentionType.DATE,
    ),
    Mention(
        "porteur-fonction",
        "Fonction du porteur de projet (ex. : Maire)",
        porteur_fonction,
    ),
    Mention(
        "porteur-qualite",
        "Qualité du porteur de projet (ex. : Maire d'Aure)",
        porteur_qualite,
    ),
    Mention(
        "porteur-civilite",
        "Civilité du porteur de projet",
        "dossier_ds.porteur_de_projet_civilite",
    ),
    Mention(
        "porteur-civilite-longue",
        "Civilité du porteur de projet (en toutes lettres)",
        porteur_civilite_longue,
    ),
    Mention(
        "formule-appel",
        "Formule d'appel (ex. : Madame le Maire)",
        formule_appel,
    ),
    Mention(
        "porteur-prenom",
        "Prénom du porteur de projet",
        "dossier_ds.porteur_de_projet_prenom",
    ),
    Mention(
        "porteur-nom", "Nom du porteur de projet", "dossier_ds.porteur_de_projet_nom"
    ),
    Mention(
        "adresse-demandeur",
        "Adresse du demandeur",
        "dossier_ds.ds_demandeur.address.two_lines",
    ),
    Mention(
        "date-arrete",
        "Date d'édition de l'arrêté",
        "",
        MentionType.DATE_NOW,
    ),
    Mention(
        "commentaire-1",
        "Commentaire 1",
        "projet.comment_1",
        MentionType.TEXT_ONLY,
    ),
    Mention(
        "commentaire-2",
        "Commentaire 2",
        "projet.comment_2",
        MentionType.TEXT_ONLY,
    ),
    Mention(
        "commentaire-3",
        "Commentaire 3",
        "projet.comment_3",
        MentionType.TEXT_ONLY,
    ),
]


MENTION_KEY_TO_MENTION: dict[str, Mention] = {m.key: m for m in MENTIONS}


def replace_mentions_in_html(htmlContent: str, enveloppe_projet: EnveloppeProjet):
    soup = BeautifulSoup(htmlContent, "html.parser")

    for span in soup.find_all("span", class_="mention"):
        key = span.get("data-id")
        if key not in MENTION_KEY_TO_MENTION:
            raise ValueError(f"Mention {key!r} inconnue.")
        value = MENTION_KEY_TO_MENTION[key].get_value(enveloppe_projet)
        normalized = value.replace("\r\n", "\n").replace("\r", "\n")
        if "\n" in normalized:
            lines = normalized.split("\n")
            fragment = BeautifulSoup("", "html.parser")
            for i, line in enumerate(lines):
                fragment.append(NavigableString(line))
                if i < len(lines) - 1:
                    fragment.append(soup.new_tag("br"))
            span.replace_with(fragment)
        else:
            span.replace_with(value)

    return str(soup)


def get_modele_perimetres(dotation: Dotation, perimetre: Perimetre) -> list[Perimetre]:
    """
    | user périmètre | DETR                     | DSIL                       |
    | -------------- | ------------------------ | -------------------------- |
    | Arrondissement | Mon arrondissement + dpt | Mon arrond. + dpt + région |
    | Département    | Mon dpt                  | Mon dpt + région           |
    | Région         | /                        | Ma région                  |
    """
    try:
        if dotation == Dotation.DETR:
            if perimetre.type == Perimetre.TYPE_ARRONDISSEMENT:
                return [
                    perimetre,
                    Perimetre.objects.get(
                        arrondissement=None, departement=perimetre.departement
                    ),
                ]
            elif perimetre.type == Perimetre.TYPE_DEPARTEMENT:
                return [perimetre]
            # La DETR est une dotation départementale, donc la région n'y a pas accès
            return []

        # DSIL
        if perimetre.type == Perimetre.TYPE_ARRONDISSEMENT:
            return [
                perimetre,
                Perimetre.objects.get(
                    arrondissement=None, departement=perimetre.departement
                ),
                Perimetre.objects.get(
                    arrondissement=None, departement=None, region=perimetre.region
                ),
            ]
        elif perimetre.type == Perimetre.TYPE_DEPARTEMENT:
            return [
                perimetre,
                Perimetre.objects.get(
                    arrondissement=None, departement=None, region=perimetre.region
                ),
            ]

        return [perimetre]

    except Perimetre.DoesNotExist:
        return [perimetre]


def duplicate_field_file(field_file: FieldFile):
    """
    Retourne (nouveau_nom, file_obj)
    Copie le contenu du fichier stocké derrière `field_file`.
    """
    if not field_file:
        return None, None

    base_name = os.path.basename(field_file.name)
    root, ext = os.path.splitext(base_name)

    # remove token (underscore + 11 random characters at the end):
    # a new one will be added (see tokenized_file_in_timestamped_folder)
    root_without_token = root[:-12]
    root = root_without_token if root_without_token else root

    new_name = f"{root}{ext}"

    # Copie efficace sans tout lire en mémoire (streaming)
    storage = field_file.storage
    with storage.open(field_file.name, "rb") as src:
        # File() wrappe le descripteur ouvert pour Django
        return new_name, File(src, name=new_name)


@lru_cache(maxsize=32)
def get_logo_base64(url):
    response = requests.get(url)
    response.raise_for_status()
    return "data:image/png;base64," + base64.b64encode(response.content).decode("utf-8")


def fix_empty_paragraphs_for_weasyprint(html: str) -> str:
    """
    WeasyPrint (comme les navigateurs) collapse les <p> qui ne contiennent que du
    whitespace ou des <br> (ils finissent avec une hauteur nulle).
    On remplace leur contenu par un espace insécable pour préserver les sauts de
    ligne issus d'un éditeur riche.
    """
    soup = BeautifulSoup(html, "html.parser")
    for p in soup.find_all("p"):
        # get_text(strip=True) retire les espaces, tabs, \n — si vide, le <p> est
        # visuellement vide (contient uniquement du whitespace et/ou des <br>)
        if not p.get_text(strip=True):
            p.clear()
            p.append("\u00a0")
    return str(soup)


# Approximate pixel width of the TipTap editor content area, used as the
# reference base when converting absolute pixel widths to CSS percentages for
# PDF rendering. Tables narrower than the full editor width are preserved at
# their proportional size (e.g. 450px → 50% on a 900px reference).
_TIPTAP_EDITOR_REFERENCE_WIDTH_PX = 900


def fix_table_widths_for_weasyprint(html: str) -> str:
    """
    TipTap (resizable: true) stores column widths in pixels in <colgroup>.
    WeasyPrint honours inline styles over the pdf.css `width: 100%` rule,
    causing tables to overflow the page.

    - Table has `width: Xpx`: convert to a percentage of
      _TIPTAP_EDITOR_REFERENCE_WIDTH_PX so narrow tables stay narrow in PDF.
    - Table has only `min-width: Xpx`: remove the inline style (CSS handles
      it); full-width tables with resized columns fall into this case.

    Col pixel widths are converted to proportional percentages in both cases.
    Columns without an explicit width share the remaining percentage equally.
    """
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        result = _table_total_and_style(table)
        if result is None:
            table.attrs.pop("style", None)
            for col in table.find_all("col"):
                col.attrs.pop("style", None)
                col.attrs.pop("width", None)
            continue
        total, new_style = result
        if new_style:
            table.attrs["style"] = new_style
        else:
            table.attrs.pop("style", None)
        cols = table.find_all("col")
        if cols:
            _apply_col_pct_widths(cols, total)
    return str(soup)


def _table_total_and_style(table) -> tuple[float, str | None] | None:
    """
    Parse the table's inline style to determine the column width reference.
    Returns (total_px, new_style) where new_style is the replacement inline
    style for the table element (None = remove it, let CSS width: 100% apply).
    Returns None if the table carries no parseable pixel width.
    """
    style = table.get("style", "")
    width_match = re.search(r"(?<!-)width\s*:\s*([\d.]+)px", style)
    if width_match:
        table_px = float(width_match.group(1))
        pct = table_px / _TIPTAP_EDITOR_REFERENCE_WIDTH_PX * 100
        return table_px, f"width: {pct:.2f}%"
    min_width_match = re.search(r"min-width\s*:\s*([\d.]+)px", style)
    if min_width_match:
        return float(min_width_match.group(1)), None
    return None


def _col_width_px(col) -> float | None:
    """Return the explicit pixel width of a <col>, or None if unset."""
    w_match = re.search(r"(?<!-)width\s*:\s*([\d.]+)px", col.get("style", ""))
    if w_match:
        return float(w_match.group(1))
    html_w = col.get("width")
    if html_w:
        try:
            return float(html_w)
        except ValueError:
            pass
    return None


def _apply_col_pct_widths(cols, total: float) -> None:
    """Convert pixel col widths to percentages of `total`. No-op if all are None."""
    col_widths = [_col_width_px(col) for col in cols]
    if all(w is None for w in col_widths):
        return
    known_sum = sum(w for w in col_widths if w is not None)
    n_unknown = col_widths.count(None)
    remaining_pct = 100 - known_sum / total * 100
    unknown_pct = remaining_pct / n_unknown if n_unknown else 0
    for col, w in zip(cols, col_widths):
        col.attrs.pop("style", None)
        col.attrs.pop("width", None)
        pct = w / total * 100 if w is not None else unknown_pct
        col.attrs["style"] = f"width: {pct:.2f}%"


def generate_pdf_for_generated_document(
    document: GeneratedDocument, *, with_qr_code: bool = True
) -> bytes:
    """
    Generate PDF bytes for a GeneratedDocument.

    When ``with_qr_code`` is True (default), a per-page QR code is rendered at
    the bottom-left of every page so a scanned, signed copy can be reattached
    to the right EnveloppeProjet. Because each page needs a *different* QR
    (the payload includes the page number), this is a two-pass render: first
    pass counts pages, second pass emits one ``@page :nth(K)`` rule per page
    with the matching QR image.

    When ``with_qr_code`` is False, a single, faster pass is rendered without
    any QR code.

    The document's size is recorded on the way: it is only known once
    rendered, and shown next to the download button.
    """
    pdf = generate_pdf_pass1(document)
    if with_qr_code:
        pdf = generate_pdf_pass2(document, count_pdf_pages(pdf))
    if document.size != len(pdf):
        GeneratedDocument.objects.filter(pk=document.pk).update(size=len(pdf))
        document.size = len(pdf)
    return pdf


def generate_pdf_pass1(document: GeneratedDocument) -> bytes:
    """Render without QR code — used for page counting or no-QR exports."""
    return _render_document_as_pdf(document, qr_css_rules="")


def generate_pdf_pass2(document: GeneratedDocument, page_count: int) -> bytes:
    """Render with per-page QR codes (requires page_count from pass 1)."""
    qr_css_rules = _build_qr_css_rules(document, page_count)
    return _render_document_as_pdf(document, qr_css_rules=qr_css_rules)


def _render_document_as_pdf(document: GeneratedDocument, qr_css_rules) -> bytes:
    return render_pdf(
        doc_title=document.verbose_name,
        logo=get_logo_base64(document.modele.logo.url),
        alt_logo=document.modele.logo_alt_text,
        top_right_text=document.modele.top_right_text,
        content=document.content,
        qr_css_rules=qr_css_rules,
    )


def render_pdf(
    *,
    doc_title: str,
    logo: str | None,
    alt_logo: str,
    top_right_text: str,
    content: str,
    qr_css_rules: str = "",
    watermark: str = "",
) -> bytes:
    """Render a document (header + HTML content) as PDF bytes.

    `logo` is a data URI (or None to render without logo).
    `watermark` is an optional text repeated on every page (e.g. for previews).
    """
    content = fix_empty_paragraphs_for_weasyprint(content)
    content = fix_table_widths_for_weasyprint(content)
    html = render_to_string(
        "gsl_notification/pdf/document.html",
        {
            "doc_title": doc_title,
            "logo": logo,
            "alt_logo": alt_logo,
            "top_right_text": top_right_text.strip(),
            "content": mark_safe(content),
            "qr_css_rules": mark_safe(qr_css_rules),
            "watermark": watermark,
        },
    )
    return HTML(
        string=html,
        url_fetcher=DjangoURLFetcher(),
        base_url=settings.STATIC_ROOT,
    ).write_pdf()


def logo_data_uri(logo) -> str | None:
    """Return a data URI for a logo, stored (`FieldFile`) or just uploaded."""
    if not logo:
        return None
    if isinstance(logo, FieldFile):
        return get_logo_base64(logo.url)
    mime_type = mimetypes.guess_type(logo.name)[0] or "image/png"
    logo.seek(0)
    encoded = base64.b64encode(logo.read()).decode("utf-8")
    logo.seek(0)
    return f"data:{mime_type};base64,{encoded}"


def count_pdf_pages(pdf_bytes: bytes) -> int:
    with Pdf.open(io.BytesIO(pdf_bytes)) as pdf:
        return len(pdf.pages)


def _build_qr_css_rules(document: GeneratedDocument, page_count: int) -> str:
    """Return CSS with one ``@page :nth(K)`` rule per page, each carrying its QR."""
    ds_number = document.enveloppe_projet.dossier_ds.ds_number
    annee = document.enveloppe_projet.enveloppe.annee
    dotation = document.enveloppe_projet.dotation
    rules = []
    for page in range(1, page_count + 1):
        payload = build_payload(ds_number, annee, dotation, document.type, page)
        data_uri = generate_qr_png_data_uri(payload)
        rules.append(
            f"@page :nth({page}) {{ @bottom-left {{ content: url('{data_uri}'); }} }}"
        )
    return "\n".join(rules)


def log_generated_document_action(user, enveloppe_projet, document, is_creating):
    action_type = (
        ProjetAction.TYPE_DOC_GENERATED
        if is_creating
        else ProjetAction.TYPE_DOC_MODIFIED
    )
    ProjetAction.objects.create(
        projet=enveloppe_projet.projet,
        action_type=action_type,
        actor=user,
        source=ProjetAction.SOURCE_TURGOT,
        dotation=enveloppe_projet.dotation,
        document_name=document.verbose_name,
    )


def merge_generated_documents_into_pdf(
    documents: list[GeneratedDocument],
) -> bytes:
    """Merge already-generated documents (e.g. arrêté, lettre) into one PDF,
    in the given order."""
    documents_file_bytes = [
        io.BytesIO(
            generate_pdf_for_generated_document(doc, with_qr_code=doc.with_qr_code)
        )
        for doc in documents
    ]
    return merge_pdf_bytes(documents_file_bytes)
