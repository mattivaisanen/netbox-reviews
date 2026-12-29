"""
Background syncs of sources, in NetBox's worker:

- SourceSchedule runs every 15 minutes, starts a sync of each enabled
  source whose sync interval has passed, and opens the first review of
  groups whose set time has come;
- SourceSync syncs one source, for the schedule or "Sync Now".
"""
from netbox.jobs import JobRunner, system_job

from ..bundles import open_first_reviews
from ..models import Source
from ..notices import review_opened
from ..settings import get_setting
from .sync import sync_source


class SourceSync(JobRunner):
    class Meta:
        name = 'Source sync'

    @classmethod
    def enqueue(cls, *args, **kwargs):
        # A large directory takes longer than the worker's default limit.
        kwargs.setdefault('job_timeout', get_setting('sync_timeout'))
        return super().enqueue(*args, **kwargs)

    def run(self, *args, **kwargs):
        source = self.job.object
        result = sync_source(source)
        self.logger.info(f'{source}: {result}')
        for text in result.not_read:
            self.logger.warning(text)
        for error in result.errors:
            self.logger.error(error)


@system_job(interval=15)
class SourceSchedule(JobRunner):
    class Meta:
        name = 'Source sync schedule'

    def run(self, *args, **kwargs):
        for source in Source.objects.filter(enabled=True):
            if source.sync_due:
                # Does nothing while an earlier sync of the source is still waiting or running.
                job = SourceSync.enqueue_once(instance=source)
                self.logger.info(f'{source}: job {job.pk}')
        for review in open_first_reviews():
            review_opened(review)
            self.logger.info(f'{review}: first review opened')
