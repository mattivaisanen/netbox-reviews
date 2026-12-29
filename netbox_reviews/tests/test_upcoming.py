"""The dashboard widget: which reviews it lists, and for whom."""
from datetime import timedelta

from django.test import RequestFactory, TestCase
from django.utils import timezone

from users.models import Group, Owner, User

from ..bundles import open_due_reviews
from ..choices import RoundStatusChoices
from ..models import Review
from ..upcoming import upcoming_reviews
from ..widgets import ReviewsWidget
from .utils import make_policy, make_site, make_user


class UpcomingReviewsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='admin', is_superuser=True)
        self.owner = Owner.objects.create(name='Network team')
        for name in ('Site A', 'Site B'):
            make_site(name, owner=self.owner)
        self.today = timezone.localdate()

    def test_reviews_and_not_their_objects(self):
        make_policy('Open', bundle_by='owner', first_due_in_days=5, review_days=30)
        open_due_reviews()
        # Submitted with a follow-up left to do.
        policy = make_policy('Waiting', bundle_by='', first_due_in_days=90, review_days=30)
        Review.objects.create(policy=policy, name='Waiting', status=RoundStatusChoices.FOLLOW_UP,
                              due_date=self.today - timedelta(days=9), submitted_at=timezone.now())
        make_policy('Next', bundle_by='owner', first_due_in_days=50, review_days=30)
        make_policy('Later', bundle_by='owner', first_due_in_days=90, review_days=30)
        make_policy('Single', first_due_in_days=10)

        rows = upcoming_reviews(self.admin, days=30)
        self.assertEqual(
            [(row.name.split(':')[0], row.status, row.date - self.today, row.detail) for row in rows],
            [
                ('Open', 'Due soon', timedelta(days=5), ''),
                ('Single', 'Due soon', timedelta(days=10), '2 objects'),
                ('Waiting', 'Follow-ups open', timedelta(0), ''),
                ('Next', 'Planned', timedelta(days=20), ''),
            ],
        )

        # The planned date is the day the schedule opens the review, under the same name.
        opens = rows[-1].date
        self.assertEqual(open_due_reviews(today=opens - timedelta(days=1)), [])
        self.assertEqual([review.name for review in open_due_reviews(today=opens)], [rows[-1].name])

    def test_only_mine_and_limited_users(self):
        group = Group.objects.create(name='Reviewers')
        make_policy('Theirs', bundle_by='', first_due_in_days=50, review_days=30, reviewer_group=group)
        make_policy('Mine', bundle_by='', first_due_in_days=50, review_days=30)
        user = make_user()
        self.assertEqual(len(upcoming_reviews(user, days=30)), 2)
        self.assertEqual([row.name.split()[0] for row in upcoming_reviews(user, days=30, mine=True)], ['Mine'])

        nobody = User.objects.create_user(username='nobody')
        self.assertEqual(upcoming_reviews(nobody, days=30), [])
        # The owner's name is in the review's name, so a user who may not view owners gets no row.
        make_policy('Owners', bundle_by='owner', first_due_in_days=50, review_days=30)
        self.assertNotIn('Network team', ' '.join(row.name for row in upcoming_reviews(user, days=30)))

    def test_widget_saved_by_an_older_version(self):
        make_policy('Open', bundle_by='', first_due_in_days=-1)
        open_due_reviews()
        request = RequestFactory().get('/')
        request.user = self.admin
        html = ReviewsWidget(config={'only_mine': False}).render(request)
        review = Review.objects.get()
        self.assertInHTML(review.name, html)
        self.assertIn(review.get_absolute_url(), html)
        self.assertNotIn('Site A', html)
