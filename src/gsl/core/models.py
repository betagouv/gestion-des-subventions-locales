import uuid
from contextlib import contextmanager

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, UniqueConstraint
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _


class BaseModel(models.Model):
    created_at = models.DateTimeField("Date de création", auto_now_add=True)
    updated_at = models.DateTimeField("Date de modification", auto_now=True)

    class Meta:
        abstract = True

    def __str__(self):
        return f"{self._meta.verbose_name} {self.pk}"


class Region(BaseModel):
    insee_code = models.CharField("Code INSEE", unique=True, primary_key=True)
    name = models.CharField("Nom")

    class Meta:
        verbose_name = "Région"
        ordering = ["name"]

    def __str__(self):
        return f"Région {self.insee_code} - {self.name}"


class Departement(BaseModel):
    insee_code = models.CharField("Code INSEE", unique=True, primary_key=True)
    name = models.CharField("Nom")
    region = models.ForeignKey(Region, on_delete=models.PROTECT)
    active = models.BooleanField(
        "Préfecture embarquée",
        default=False,
        help_text=(
            "Préfecture embarquée disposant d'utilisateurs (utilisé pour les "
            "statistiques). N'influence plus la synchronisation des dossiers."
        ),
    )

    class Meta:
        verbose_name = "Département"
        ordering = ["insee_code"]

    def __str__(self):
        return f"Dép. {self.insee_code} - {self.name}"


class Arrondissement(BaseModel):
    insee_code = models.CharField("Code INSEE", unique=True, primary_key=True)
    name = models.CharField("Nom")
    departement = models.ForeignKey(Departement, on_delete=models.PROTECT)

    def __str__(self):
        return f"Arr. {self.insee_code} - {self.name}"


class Commune(BaseModel):
    insee_code = models.CharField("Code INSEE", unique=True, primary_key=True)
    name = models.CharField("Nom")
    departement = models.ForeignKey(Departement, on_delete=models.PROTECT)
    arrondissement = models.ForeignKey(
        Arrondissement, on_delete=models.PROTECT, null=True
    )

    def __str__(self):
        return f"Commune {self.insee_code} - {self.name}"


class Adresse(BaseModel):
    label = models.TextField("Adresse complète")
    postal_code = models.CharField("Code postal", blank=True)
    commune = models.ForeignKey(
        Commune, on_delete=models.PROTECT, null=True, blank=True
    )
    street_address = models.CharField("Adresse", blank=True)

    def __str__(self):
        if self.commune:
            return f"{self.street_address} {self.postal_code} {self.commune.name}"
        return self.label

    @property
    def two_lines(self):
        if self.commune:
            return f"{self.street_address}\n{self.postal_code} {self.commune.name}"
        return self.label

    def update_from_raw_ds_data(self, raw_ds_data):
        if isinstance(raw_ds_data, str):
            self.label = raw_ds_data
            return self
        self.label = str(raw_ds_data.get("label", ""))
        self.postal_code = str(raw_ds_data.get("postalCode", ""))
        self.street_address = str(raw_ds_data.get("streetAddress", ""))

        if all(
            raw_ds_data.get(key)
            for key in (
                "cityName",
                "cityCode",
                "departmentName",
                "departmentCode",
                "regionName",
                "regionCode",
            )
        ):
            region, _ = Region.objects.get_or_create(
                insee_code=raw_ds_data.get("regionCode"),
                defaults={
                    "name": raw_ds_data.get("regionName"),
                },
            )
            departement, _ = Departement.objects.get_or_create(
                insee_code=raw_ds_data.get("departmentCode"),
                defaults={
                    "name": raw_ds_data.get("departmentName"),
                    "region": region,
                },
            )
            commune, _ = Commune.objects.get_or_create(
                insee_code=raw_ds_data.get("cityCode"),
                defaults={
                    "name": raw_ds_data.get("cityName"),
                    "departement": departement,
                },
            )
            self.commune = commune
        return self


class PerimetreManager(models.Manager):
    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("arrondissement", "departement", "region")
            .order_by(
                F("region_id").asc(nulls_first=True),
                F("departement_id").asc(nulls_first=True),
                F("arrondissement_id").asc(nulls_first=True),
            )
        )


class Perimetre(BaseModel):
    TYPE_REGION = "Région"
    TYPE_DEPARTEMENT = "Département"
    TYPE_ARRONDISSEMENT = "Arrondissement"

    region = models.ForeignKey(
        Region,
        verbose_name="Région",
        on_delete=models.PROTECT,
    )
    departement = models.ForeignKey(
        Departement,
        verbose_name="Département",
        null=True,
        on_delete=models.PROTECT,
        blank=True,
    )
    arrondissement = models.ForeignKey(
        Arrondissement,
        verbose_name="Arrondissement",
        null=True,
        on_delete=models.PROTECT,
        blank=True,
    )

    objects = PerimetreManager()

    class Meta:
        verbose_name = "Périmètre"
        constraints = (
            UniqueConstraint(
                name="unicity_by_perimeter",
                fields=(
                    "region",
                    "departement",  # nullable
                    "arrondissement",  # nullable
                ),
                nulls_distinct=False,  # important because some fields are nullable
            ),
        )

    def __str__(self):
        name = f"{self.type} | {self.region.name}"
        if self.departement_id:
            name += f" - {self.departement.name}"
        if self.arrondissement_id:
            name += f" - {self.arrondissement.name}"
        return name

    def clean(self):
        errors = []

        if self.departement and self.region and self.departement.region != self.region:
            errors.append(
                "Le département doit appartenir à la même région que le périmètre."
            )

        if self.arrondissement and not self.departement:
            errors.append(
                "Un arrondissement ne peut être sélectionné sans département."
            )
        elif (
            self.arrondissement
            and self.departement
            and self.arrondissement.departement != self.departement
        ):
            errors.append(
                "L'arrondissement sélectionné doit appartenir à son département."
            )

        if errors:
            raise ValidationError(errors)

    def contains(self, other_perimetre):
        if self == other_perimetre:
            return False  # strict comparison
        if self.departement is None:  # self is a Region
            return (
                other_perimetre.departement is not None
                and other_perimetre.region == self.region
            )
        if self.arrondissement is None:  # self is a Departement
            return (
                other_perimetre.arrondissement is not None
                and other_perimetre.departement == self.departement
            )
        return False

    def contains_or_equal(self, other_perimetre):
        return self == other_perimetre or self.contains(other_perimetre)

    @property
    def type(self):
        if self.departement is None:
            return self.TYPE_REGION
        if self.arrondissement is None:
            return self.TYPE_DEPARTEMENT
        return self.TYPE_ARRONDISSEMENT

    @property
    def entity_name(self):
        if self.departement is None:
            return self.region.name
        if self.arrondissement is None:
            return self.departement.name
        return self.arrondissement.name

    def children(
        self,
        max_depth=2,
    ):
        if self.type == self.TYPE_ARRONDISSEMENT:
            return Perimetre.objects.none()

        if self.type == self.TYPE_REGION and max_depth == 1:
            return Perimetre.objects.filter(region=self.region, arrondissement=None)

        kwargs = {"region_id": self.region_id}
        if self.departement_id:
            kwargs["departement_id"] = self.departement_id

        return Perimetre.objects.filter(**kwargs).exclude(id=self.id)

    @cached_property
    def parent(self):
        if self.arrondissement_id:
            return Perimetre.objects.get_or_create(
                region_id=self.region_id,
                departement_id=self.departement_id,
                arrondissement_id=None,
            )[0]
        elif self.departement_id:
            return Perimetre.objects.get_or_create(
                region_id=self.region_id, departement_id=None, arrondissement_id=None
            )[0]
        return None

    def ancestors(self):
        if self.departement_id:
            region_perimetre_qs = Perimetre.objects.filter(
                region_id=self.region_id, departement_id=None, arrondissement_id=None
            ).order_by()  # clear default ordering for union compatibility
            if self.arrondissement_id:
                departement_perimetre_qs = Perimetre.objects.filter(
                    region_id=self.region_id,
                    departement_id=self.departement_id,
                    arrondissement_id=None,
                ).order_by()  # clear default ordering for union compatibility
                return region_perimetre_qs.union(departement_perimetre_qs)
            return region_perimetre_qs
        return Perimetre.objects.none()


class ImportState(models.Model):
    """État générique d'une synchronisation d'import externe (une ligne par
    import, identifiée par `key`).

    Le modèle ne connaît aucune structure métier : c'est le service qui pilote
    l'import qui décide de ce qu'il stocke dans `data` (curseur de pagination,
    dernier identifiant importé, etc.) pour pouvoir reprendre après une
    interruption plutôt que de tout refaire depuis le début.
    """

    key = models.SlugField(max_length=100, unique=True, verbose_name="Import")
    data = models.JSONField(default=dict, blank=True, verbose_name="État")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Mis à jour le")

    class Meta:
        verbose_name = "État d'import"
        verbose_name_plural = "États d'import"

    def __str__(self):
        return f"Import {self.key}"

    @classmethod
    def load(cls, key: str) -> "ImportState":
        obj, _ = cls.objects.get_or_create(key=key)
        return obj


class CollegueManager(UserManager):
    def get_or_create_from_email(self, email: str) -> "Collegue":
        """Get or create a Collegue for the given email. A new Collegue is
        created inactive (no login) with an unusable password: it exists
        only to be referenced as the actor of an action attributed to that
        email (e.g. a DN traitement's emailAgentTraitant)."""
        email = email.strip().lower()
        collegue, created = self.get_or_create(
            email=email, defaults={"username": email, "is_active": False}
        )
        if created:
            collegue.set_unusable_password()
            collegue.save(update_fields=["password"])
        return collegue


class Collegue(AbstractUser):
    objects = CollegueManager()

    is_staff = models.BooleanField(
        _("staff status"),
        default=False,
        help_text=_(
            "Donne accès au site d'administration avec toutes les permissions "
            "(ajout, modification, suppression) sur les modèles métiers de Turgot."
        ),
    )
    is_superuser = models.BooleanField(
        _("superuser status"),
        default=False,
        help_text=_(
            "Administration technique : donne toutes les permissions "
            "y compris la gestion des utilisateurs et de leurs droits."
        ),
    )
    email = models.EmailField(_("email address"), blank=True, unique=True)
    proconnect_sub = models.UUIDField(
        "Identifiant unique proconnect", null=True, blank=True
    )
    proconnect_uid = models.CharField("ID chez le FI", default="", blank=True)
    proconnect_idp_id = models.UUIDField("Identifiant du FI", null=True, blank=True)
    proconnect_siret = models.CharField(
        "SIRET",
        default="",
        blank=True,
    )
    proconnect_chorusdt = models.CharField(
        "Entité ministérielle / Matricule Agent",
        default="",
        blank=True,
    )
    perimetre = models.ForeignKey(
        Perimetre, on_delete=models.PROTECT, null=True, blank=True
    )
    ds_profile = models.OneToOneField(
        "gsl_demarches_simplifiees.Profile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    comment = models.TextField("Commentaire", blank=True, default="")

    @property
    def ds_id(self) -> str:
        if self.ds_profile:
            return self.ds_profile.ds_id
        return ""

    def __str__(self) -> str:
        if self.first_name or self.last_name:
            return f"{self.first_name} {self.last_name}".strip()
        return self.username


class BulkItemError(Exception):
    """An expected failure of one item of a bulk job, recorded in its report."""


class BulkActionsJobQuerySet(models.QuerySet):
    def unfinished(self):
        return self.filter(
            status__in=(BulkActionsJob.Status.PENDING, BulkActionsJob.Status.RUNNING)
        )


class BulkActionsJob(BaseModel):
    """
    Tracks an async bulk action run item by item by a Celery task. Generic: the
    creator stores the ids to process in `object_ids` and whatever its task
    needs in `params`; the task records each item's outcome on this row, and the
    browser polls a view that reads it.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "En attente"
        RUNNING = "running", "En cours"
        DONE = "done", "Terminé"

    # Client event sent with the view response that sees the job done, for the
    # page to reload what the job changed. Templates listen to it by name.
    DONE_EVENT = "bulk-action-done"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Set by the creator, e.g. "bulk_notification"
    action = models.CharField("Action", max_length=64)
    created_by = models.ForeignKey(Collegue, on_delete=models.PROTECT)
    object_ids = models.JSONField(default=list)
    params = models.JSONField(default=dict)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    processed = models.PositiveIntegerField(default=0)
    # [{"object_id": ..., "label": str, "message": str}, ...]
    report = models.JSONField(default=list)
    # Optional: at most one active job per (action, lock_key), e.g. "simulation:<id>"
    lock_key = models.CharField(max_length=128, blank=True, default="")

    objects = BulkActionsJobQuerySet.as_manager()

    class Meta:
        verbose_name = "Action en masse"
        verbose_name_plural = "Actions en masse"
        ordering = ("-created_at",)
        constraints = (
            UniqueConstraint(
                fields=("action", "lock_key"),
                condition=models.Q(status__in=("pending", "running"))
                & ~models.Q(lock_key=""),
                name="uq_bulkactionsjob_active_per_action_and_lock_key",
            ),
        )

    @property
    def total(self) -> int:
        return len(self.object_ids)

    @property
    def is_unfinished(self) -> bool:
        return self.status in (self.Status.PENDING, self.Status.RUNNING)

    @property
    def has_errors(self) -> bool:
        return bool(self.report)

    @property
    def succeeded_count(self) -> int:
        return self.processed - len(self.report)

    @contextmanager
    def running(self):
        """
        Marks the job running for the duration of the block, then done.

        Whatever escapes the block (programming error, DB outage…) still marks
        the job done, with a crash entry in its report so the UI stops polling,
        and propagates so Celery and Sentry see the traceback. Expected per-item
        failures are the task's to record with `record_error`.
        """
        self.status = self.Status.RUNNING
        self.save(update_fields=["status", "updated_at"])
        try:
            yield
            self.status = self.Status.DONE
            self.save(update_fields=["status", "updated_at"])
        finally:
            # Read back from the DB: the in-memory status may say DONE while
            # the save above failed.
            current = (
                BulkActionsJob.objects.filter(pk=self.pk)
                .only("status", "report")
                .first()
            )
            if current is not None and current.status != self.Status.DONE:
                crash_error = {
                    "object_id": None,
                    "label": "Traitement",
                    "message": "Erreur inattendue : le traitement a été interrompu.",
                }
                current.report = [*current.report, crash_error]
                current.status = self.Status.DONE
                current.save(update_fields=["status", "report", "updated_at"])

    # F() makes the increment atomic in DB: a stale instance of the same job
    # would otherwise overwrite `processed` and lose increments. The refresh is
    # then needed to replace the F() expression with the actual value.
    def record_success(self) -> None:
        BulkActionsJob.objects.filter(pk=self.pk).update(
            processed=F("processed") + 1, updated_at=timezone.now()
        )
        self.refresh_from_db(fields=["processed", "updated_at"])

    def record_error(self, object_id, label: str, message: str) -> None:
        self.report.append({"object_id": object_id, "label": label, "message": message})
        BulkActionsJob.objects.filter(pk=self.pk).update(
            processed=F("processed") + 1, report=self.report, updated_at=timezone.now()
        )
        self.refresh_from_db(fields=["processed", "report", "updated_at"])

    def errors_summary(self) -> dict[str, list[str]]:
        """Error labels grouped by message, in order of first occurrence."""
        summary: dict[str, list[str]] = {}
        for error in self.report:
            summary.setdefault(error["message"], []).append(error["label"])
        return summary
