import logging
from typing import List

from celery import shared_task
from django.db.models import OuterRef, Subquery

from dn.sync.models import Profile
from gsl.core.bulk_actions import JOB_HANDLERS
from gsl.core.models import BulkActionsJob, BulkItemError, Collegue

logger = logging.getLogger(__name__)


@shared_task
def run_bulk_actions_job(job_id: str) -> None:
    """
    Processes every object of `job` one at a time, so a failure on one is
    recorded in the report and the next one is attempted. Any other exception
    stops the job before its handler's finalize.
    """
    job = BulkActionsJob.objects.select_related("created_by").get(pk=job_id)
    handler = JOB_HANDLERS[job.action]
    with job.running():
        for obj in handler.objects(job):
            try:
                handler.process(job, obj)
            except BulkItemError as exc:
                job.record_error(obj.pk, str(obj), str(exc))
            else:
                job.record_success()
        if handler.finalize is not None:
            handler.finalize(job)


@shared_task
def associate_or_update_ds_profile_to_users(user_ids: List[int]):
    users = Collegue.objects.filter(pk__in=user_ids)
    logger.info("Association de profil DN avec les utilisateurs : début")

    user_without_email_count = users.filter(email="").count()
    if user_without_email_count > 0:
        logger.info(f"{user_without_email_count} utilisateurs n'ont pas d'adresse mail")

    users.exclude(email=None).update(
        ds_profile=Subquery(
            Profile.objects.filter(ds_email=OuterRef("email")).values("pk")[:1]
        )
    )

    emails_of_user_without_profile = set(
        users.exclude(email=None)
        .filter(ds_profile__isnull=True)
        .values_list("email", flat=True)
    )

    logger.info("Association de profil DN avec les utilisateurs : fin")
    if len(emails_of_user_without_profile) > 0:
        logger.info(
            "Des emails n'ont pas été trouvés dans les groupes instructeurs des démarches",
            extra={"emails": ", ".join(emails_of_user_without_profile)},
        )
