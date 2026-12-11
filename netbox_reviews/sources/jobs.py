"""
Background syncs of sources, in NetBox's worker:

- SourceSchedule runs every 15 minutes and syncs each enabled source whose
  sync interval has passed;
- SourceSync syncs one source now ("Sync now" on the source's page).
"""
from netbox.jobs import JobRunner, system_job

from ..models import Source
from .sync import sync_source


class SourceSync(JobRunner):
    class Meta:
        name = 'Source sync'

    def run(self, *args, **kwargs):
        source = self.job.object
        result = sync_source(source)
        self.logger.info(f'{source}: {result}')
        for error in result.errors:
            self.logger.error(error)


@system_job(interval=15)
class SourceSchedule(JobRunner):
    class Meta:
        name = 'Source sync schedule'

    def run(self, *args, **kwargs):
        for source in Source.objects.filter(enabled=True):
            if source.sync_due:
                self.logger.info(f'{source}: {sync_source(source)}')
