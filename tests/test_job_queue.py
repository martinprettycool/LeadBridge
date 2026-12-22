from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, text

from leadbridge.models import Job, WebhookEvent
from leadbridge.repository import get_next_available_job
from leadbridge.service import claim_next_job


@pytest.fixture
def create_queued_job(webhook_session_factory):
    with webhook_session_factory() as session:
        now = session.scalar(select(func.now()))

    def create(*, available_in=timedelta(hours=-1), **job_fields):
        event_id = str(uuid4())
        with webhook_session_factory.begin() as session:
            webhook = WebhookEvent(event_id=event_id, payload={"event_id": event_id})
            session.add(webhook)
            session.flush()
            job = Job(
                webhook_event_id=webhook.id,
                available_at=now + available_in,
                **job_fields,
            )
            session.add(job)
            session.flush()
            return job.id

    return create


@pytest.mark.parametrize("acquire", [get_next_available_job, claim_next_job])
def test_empty_queue_returns_none(webhook_session_factory, acquire):
    with webhook_session_factory() as session:
        assert acquire(session) is None


def test_future_job_is_ineligible(webhook_session_factory, create_queued_job):
    create_queued_job(available_in=timedelta(days=1))

    with webhook_session_factory() as session:
        assert get_next_available_job(session) is None


@pytest.mark.parametrize("status", ["running", "completed", "failed"])
def test_non_pending_job_is_ineligible(
    webhook_session_factory, create_queued_job, status
):
    create_queued_job(status=status)

    with webhook_session_factory() as session:
        assert get_next_available_job(session) is None


def test_available_jobs_are_ordered_by_available_at_then_id(
    webhook_session_factory, create_queued_job
):
    # The lowest ID is available later, and the earlier jobs are inserted in reverse ID order.
    create_queued_job(id=1, available_in=timedelta(minutes=-1))
    create_queued_job(id=3)
    first_id = create_queued_job(id=2)

    with webhook_session_factory() as session:
        job = get_next_available_job(session)
        assert job is not None
        assert job.id == first_id


def test_claim_commits_running_status_and_increments_attempts_once(
    webhook_session_factory, create_queued_job
):
    job_id = create_queued_job(attempts=3)

    with webhook_session_factory() as worker:
        assert claim_next_job(worker) == job_id
        with webhook_session_factory() as verifier:
            job = verifier.get(Job, job_id)
            assert job is not None
            assert (job.status, job.attempts) == ("running", 4)

    with webhook_session_factory() as retry:
        assert claim_next_job(retry) is None

    with webhook_session_factory() as verifier:
        job = verifier.get(Job, job_id)
        assert job is not None
        assert (job.status, job.attempts) == ("running", 4)


    @pytest.mark.parametrize("job_count", [1, 2], ids=["one-job", "two-jobs"])
    def test_concurrent_workers_claim_distinct_jobs(
        webhook_session_factory, create_queued_job, job_count
    ):
        job_ids = [create_queued_job() for _ in range(job_count)]
        first_ready_to_commit = Event()
        release_first = Event()

        def hold_before_commit(_session):
            # The claim query has run and its row lock is held until the transaction ends.
            first_ready_to_commit.set()
            assert release_first.wait(timeout=25), "First worker was not released"

        def claim_first():
            with webhook_session_factory() as session:
                event.listen(session, "before_commit", hold_before_commit, once=True)
                return claim_next_job(session)

        def claim_second():
            with webhook_session_factory() as session:
                return claim_next_job(session)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(claim_first)
            try:
                assert first_ready_to_commit.wait(timeout=20), "First worker did not reach commit"
                # The fixture bounds PostgreSQL statements to 15 seconds.
                second_id = executor.submit(claim_second).result(timeout=20)
            finally:
                release_first.set()
            first_id = first.result(timeout=20)

        assert first_id == job_ids[0]
        assert second_id == (job_ids[1] if job_count == 2 else None)

        with webhook_session_factory() as verifier:
            rows = verifier.execute(select(Job.id, Job.status, Job.attempts)).all()
            assert set(rows) == {(job_id, "running", 1) for job_id in job_ids}


def test_get_next_available_job_skips_locked_rows_until_rollback(
    webhook_session_factory, create_queued_job
):
    first_id = create_queued_job(available_in=timedelta(hours=-2))
    second_id = create_queued_job()

    with (
        webhook_session_factory() as session_a,
        webhook_session_factory() as session_b,
        webhook_session_factory() as session_c,
    ):
        first = get_next_available_job(session_a)
        assert first is not None
        assert first.id == first_id

        session_b.execute(text("SET LOCAL lock_timeout = '2s'"))
        second = get_next_available_job(session_b)
        assert second is not None
        assert second.id == second_id

        session_c.execute(text("SET LOCAL lock_timeout = '2s'"))
        assert get_next_available_job(session_c) is None

        session_a.rollback()
        recovered = get_next_available_job(session_c)
        assert recovered is not None
        assert recovered.id == first_id
