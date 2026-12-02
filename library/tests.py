from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from .models import Folder, LibraryEntry, ReadingSnapshot, ReadingStatus, Tag

User = get_user_model()


class BaseShellTests(TestCase):
    """Verify the base dark-mode UI shell and root landing view."""

    def test_home_view_renders_base_shell(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'OmniShelf')
        self.assertContains(response, 'color-scheme')
        self.assertContains(response, 'css/app.css')
        self.assertContains(response, 'js/htmx.min.js')
        self.assertContains(response, 'js/alpine.min.js')
        self.assertNotContains(response, 'cdn.tailwindcss.com')


class TaxonomyModelTests(TestCase):
    """Verify user-scoped Folder, Tag, and ReadingStatus taxonomy models."""

    def setUp(self):
        self.user_a = User.objects.create_user(username='reader_a', password='StrongPassword123!')
        self.user_b = User.objects.create_user(username='reader_b', password='StrongPassword123!')

    def test_reading_status_choices(self):
        expected = {'ACTIVE', 'ON_HOLD', 'BINGE_READY', 'HIATUS', 'COMPLETED'}
        self.assertEqual(set(ReadingStatus.values), expected)

    def test_folder_unique_per_user_but_allowed_across_users(self):
        Folder.objects.create(user=self.user_a, name='Progression Fantasy', sort_order=1)
        Folder.objects.create(user=self.user_b, name='Progression Fantasy', sort_order=1)

        with self.assertRaises(IntegrityError):
            Folder.objects.create(user=self.user_a, name='Progression Fantasy')

    def test_tag_auto_slugifies_and_scopes_to_user(self):
        tag = Tag.objects.create(user=self.user_a, name='Time Loop')
        self.assertEqual(tag.slug, 'time-loop')

        tag_b = Tag.objects.create(user=self.user_b, name='Time Loop')
        self.assertEqual(tag_b.slug, 'time-loop')

        with self.assertRaises(IntegrityError):
            Tag.objects.create(user=self.user_a, name='Time Loop')


class LibraryEntryAndSnapshotTests(TestCase):
    """Verify LibraryEntry domain parsing, ReadingSnapshot history, and cascade rules."""

    def setUp(self):
        self.user = User.objects.create_user(username='shelf_owner', password='StrongPassword123!')
        self.folder = Folder.objects.create(user=self.user, name='Sci-Fi')
        self.tag = Tag.objects.create(user=self.user, name='Hard Sci-Fi')

    def test_source_domain_auto_extracted_on_save(self):
        entry = LibraryEntry.objects.create(
            user=self.user,
            custom_title='The Last Starlight',
            current_uri='https://www.royalroad.com/fiction/12345/chapter/42',
            chapter_label='Ch. 42',
            folder=self.folder,
        )
        entry.tags.add(self.tag)
        self.assertEqual(entry.source_domain, 'royalroad.com')

        entry.current_uri = 'https://reddit.com/r/HFY/comments/abc/ch_43'
        entry.save()
        self.assertEqual(entry.source_domain, 'reddit.com')

    def test_reading_snapshot_history_and_cascade(self):
        entry = LibraryEntry.objects.create(
            user=self.user,
            custom_title='Chronicles of Void',
            current_uri='https://example.com/ch-1',
            chapter_label='Ch. 1',
        )
        snap = ReadingSnapshot.objects.create(
            entry=entry,
            uri='https://example.com/ch-1',
            chapter_label='Ch. 1',
            notes='Started arc 1',
        )
        self.assertEqual(entry.snapshots.count(), 1)
        self.assertEqual(entry.snapshots.first(), snap)

        entry.delete()
        self.assertEqual(ReadingSnapshot.objects.count(), 0)

    def test_deleting_folder_sets_entry_folder_null(self):
        entry = LibraryEntry.objects.create(
            user=self.user,
            custom_title='Orbital Drift',
            current_uri='https://example.com/ch-5',
            folder=self.folder,
        )
        self.folder.delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.folder)


class GrandLibraryDashboardTests(TestCase):
    """Verify GrandLibraryView rendering, empty state, 15+ cards, and user isolation."""

    def setUp(self):
        self.user_a = User.objects.create_user(username='dash_a', password='StrongPassword123!')
        self.user_b = User.objects.create_user(username='dash_b', password='StrongPassword123!')

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse('library:dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response.url)

    def test_dashboard_empty_state_onboarding(self):
        self.client.force_login(self.user_a)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your Grand Library is empty')
        self.assertEqual(response.context['total_count'], 0)

    def test_dashboard_renders_fifteen_plus_entries_with_isolation(self):
        folder = Folder.objects.create(user=self.user_a, name='Favorites')
        tag = Tag.objects.create(user=self.user_a, name='LitRPG')

        statuses = list(ReadingStatus.values)
        for idx in range(1, 17):
            entry = LibraryEntry.objects.create(
                user=self.user_a,
                custom_title=f'Serial Saga #{idx}',
                current_uri=f'https://www.royalroad.com/fiction/{idx}/chapter/{idx * 10}',
                chapter_label=f'Ch. {idx * 10}',
                status=statuses[idx % len(statuses)],
                folder=folder,
                custom_cover_url='https://example.com/cover.jpg' if idx % 2 == 0 else '',
                notes=f'Stopped right before arc {idx}.',
            )
            entry.tags.add(tag)

        # Entry owned by user_b must never appear on user_a's dashboard
        LibraryEntry.objects.create(
            user=self.user_b,
            custom_title='Secret Private Story B',
            current_uri='https://reddit.com/r/HFY/comments/secret/ch1',
            chapter_label='Ch. 1',
        )

        self.client.force_login(self.user_a)
        response = self.client.get(reverse('library:dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_count'], 16)
        self.assertContains(response, 'Serial Saga #1')
        self.assertContains(response, 'Serial Saga #16')
        self.assertContains(response, 'royalroad.com')
        self.assertContains(response, 'Deep-Link Resume')
        self.assertContains(response, 'Ch. 160')
        self.assertNotContains(response, 'Secret Private Story B')


class LibraryEntryCrudModalTests(TestCase):
    """Verify HTMX story creation, metadata customization, cover uploads, and CRUD isolation."""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='crud_a', password='StrongPassword123!')
        cls.user_b = User.objects.create_user(username='crud_b', password='StrongPassword123!')
        cls.folder_a = Folder.objects.create(user=cls.user_a, name='Cultivation')
        cls.tag_a = Tag.objects.create(user=cls.user_a, name='Regression')

    def _make_test_image(self):
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        buf = BytesIO()
        Image.new('RGB', (120, 160), color=(99, 102, 241)).save(buf, format='PNG')
        return SimpleUploadedFile('cover.png', buf.getvalue(), content_type='image/png')

    def test_htmx_create_story_with_custom_cover_upload(self):
        import shutil
        import tempfile
        from django.test import override_settings

        tmp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=tmp_media):
                self.client.force_login(self.user_a)
                response = self.client.post(
                    reverse('library:entry_create'),
                    {
                        'custom_title': 'Chronicles of the Spire',
                        'original_source_title': 'spire-novel-raw-blog',
                        'current_uri': 'https://www.royalroad.com/fiction/999/chapter/14',
                        'chapter_label': 'Ch. 14',
                        'status': ReadingStatus.BINGE_READY,
                        'folder': str(self.folder_a.pk),
                        'tags': [str(self.tag_a.pk)],
                        'custom_cover_image': self._make_test_image(),
                        'notes': 'Stopped right before the tournament finals.',
                    },
                    HTTP_HX_REQUEST='true',
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn('closeModal', response['HX-Trigger'])
                self.assertContains(response, 'Chronicles of the Spire')
                self.assertContains(response, 'Stopped right before the tournament finals.')

                entry = LibraryEntry.objects.get(user=self.user_a, custom_title='Chronicles of the Spire')
                self.assertTrue(bool(entry.custom_cover_image))
                self.assertIn('covers/', entry.cover_src)
                self.assertEqual(entry.snapshots.count(), 1)
                self.assertContains(response, entry.cover_src)
        finally:
            shutil.rmtree(tmp_media, ignore_errors=True)

    def test_htmx_update_and_delete_entry(self):
        entry = LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Generic Blog Post #1',
            current_uri='https://example.com/ch-1',
            chapter_label='Ch. 1',
        )
        self.client.force_login(self.user_a)

        get_update_resp = self.client.get(
            reverse('library:entry_update', kwargs={'pk': entry.pk}),
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(get_update_resp.status_code, 200)
        self.assertNotContains(get_update_resp, 'Chapter / Progress Label')
        self.assertNotContains(get_update_resp, 'name="chapter_label"')

        update_resp = self.client.post(
            reverse('library:entry_update', kwargs={'pk': entry.pk}),
            {
                'custom_title': 'Clean Custom Alias',
                'original_source_title': 'Generic Blog Post #1',
                'current_uri': 'https://example.com/ch-2',
                'status': ReadingStatus.ACTIVE,
                'custom_cover_url': 'https://example.com/custom-art.jpg',
                'notes': 'Updated context note',
            },
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(update_resp.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.custom_title, 'Clean Custom Alias')
        self.assertEqual(entry.chapter_label, 'Ch. 1')
        self.assertEqual(entry.cover_src, 'https://example.com/custom-art.jpg')

        delete_resp = self.client.post(
            reverse('library:entry_delete', kwargs={'pk': entry.pk}),
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(delete_resp.status_code, 200)
        self.assertFalse(LibraryEntry.objects.filter(pk=entry.pk).exists())

    def test_cross_user_crud_isolation_enforced(self):
        entry_a = LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='User A Private Novel',
            current_uri='https://example.com/private-ch-1',
        )
        self.client.force_login(self.user_b)

        # User B cannot view, edit, or delete User A's entry
        self.assertEqual(
            self.client.get(reverse('library:entry_update', kwargs={'pk': entry_a.pk})).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse('library:entry_update', kwargs={'pk': entry_a.pk}),
                {'custom_title': 'Hacked', 'current_uri': 'https://evil.com', 'status': ReadingStatus.ACTIVE},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse('library:entry_delete', kwargs={'pk': entry_a.pk})).status_code,
            404,
        )
        entry_a.refresh_from_db()
        self.assertEqual(entry_a.custom_title, 'User A Private Novel')

        # User B cannot bind User A's folder when creating an entry
        bad_create = self.client.post(
            reverse('library:entry_create'),
            {
                'custom_title': 'User B Story',
                'current_uri': 'https://example.com/b-ch-1',
                'status': ReadingStatus.ACTIVE,
                'folder': str(self.folder_a.pk),
            },
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(bad_create.status_code, 200)
        self.assertFalse(LibraryEntry.objects.filter(user=self.user_b, custom_title='User B Story').exists())


class TaxonomySidebarAndFilteringTests(TestCase):
    """Verify HTMX Folder/Tag sidebar CRUD and filtering by Folder ID, Tag slug, and ReadingStatus."""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='tax_a', password='StrongPassword123!')
        cls.user_b = User.objects.create_user(username='tax_b', password='StrongPassword123!')

    def test_folder_htmx_crud_and_user_isolation(self):
        self.client.force_login(self.user_a)
        create_resp = self.client.post(
            reverse('library:folder_create'),
            {'name': 'Progression Fantasy', 'color_hex': '#10b981'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(create_resp.status_code, 200)
        self.assertContains(create_resp, 'Progression Fantasy')
        folder = Folder.objects.get(user=self.user_a, name='Progression Fantasy')

        # Rename folder
        rename_resp = self.client.post(
            reverse('library:folder_rename', kwargs={'pk': folder.pk}),
            {'name': 'Top Progression', 'color_hex': '#10b981'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(rename_resp.status_code, 200)
        folder.refresh_from_db()
        self.assertEqual(folder.name, 'Top Progression')

        # Cross-tenant isolation: user_b cannot rename or delete user_a's folder
        self.client.force_login(self.user_b)
        self.assertEqual(
            self.client.post(
                reverse('library:folder_rename', kwargs={'pk': folder.pk}),
                {'name': 'Stolen'},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse('library:folder_delete', kwargs={'pk': folder.pk})).status_code,
            404,
        )

        # Owner deletes folder cleanly
        self.client.force_login(self.user_a)
        del_resp = self.client.post(
            reverse('library:folder_delete', kwargs={'pk': folder.pk}),
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(Folder.objects.filter(pk=folder.pk).exists())

    def test_tag_htmx_crud_and_slug_update(self):
        self.client.force_login(self.user_a)
        create_resp = self.client.post(
            reverse('library:tag_create'),
            {'name': 'Time Loop'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(create_resp.status_code, 200)
        tag = Tag.objects.get(user=self.user_a, slug='time-loop')

        rename_resp = self.client.post(
            reverse('library:tag_rename', kwargs={'pk': tag.pk}),
            {'name': 'Loop Fantasy'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(rename_resp.status_code, 200)
        tag.refresh_from_db()
        self.assertEqual(tag.name, 'Loop Fantasy')
        self.assertEqual(tag.slug, 'loop-fantasy')

        del_resp = self.client.post(
            reverse('library:tag_delete', kwargs={'pk': tag.pk}),
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(Tag.objects.filter(pk=tag.pk).exists())

    def test_filtering_by_folder_tag_and_reading_status(self):
        folder_sf = Folder.objects.create(user=self.user_a, name='Sci-Fi')
        folder_f = Folder.objects.create(user=self.user_a, name='Fantasy')
        tag_loop = Tag.objects.create(user=self.user_a, name='Time Loop')
        tag_mecha = Tag.objects.create(user=self.user_a, name='Mecha')

        e1 = LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Starbound Loop',
            current_uri='https://royalroad.com/ch1',
            status=ReadingStatus.ACTIVE,
            folder=folder_sf,
        )
        e1.tags.add(tag_loop)

        e2 = LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Iron Titan',
            current_uri='https://royalroad.com/ch2',
            status=ReadingStatus.BINGE_READY,
            folder=folder_sf,
        )
        e2.tags.add(tag_mecha)

        LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Arcane Hold',
            current_uri='https://royalroad.com/ch3',
            status=ReadingStatus.ON_HOLD,
            folder=folder_f,
        )

        LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Loose Story',
            current_uri='https://royalroad.com/ch4',
            status=ReadingStatus.COMPLETED,
            folder=None,
        )

        self.client.force_login(self.user_a)

        # Filter by Folder ID
        r_folder = self.client.get(reverse('library:dashboard'), {'folder': str(folder_sf.pk)})
        self.assertContains(r_folder, 'Starbound Loop')
        self.assertContains(r_folder, 'Iron Titan')
        self.assertNotContains(r_folder, 'Arcane Hold')
        self.assertNotContains(r_folder, 'Loose Story')

        # Filter by Unfiled
        r_unfiled = self.client.get(reverse('library:dashboard'), {'folder': 'unfiled'})
        self.assertContains(r_unfiled, 'Loose Story')
        self.assertNotContains(r_unfiled, 'Starbound Loop')

        # Filter by Tag slug
        r_tag = self.client.get(reverse('library:dashboard'), {'tag': 'time-loop'})
        self.assertContains(r_tag, 'Starbound Loop')
        self.assertNotContains(r_tag, 'Iron Titan')

        # Filter by ReadingStatus
        r_status = self.client.get(
            reverse('library:dashboard'),
            {'status': ReadingStatus.BINGE_READY},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(r_status.status_code, 200)
        self.assertContains(r_status, 'Iron Titan')
        self.assertNotContains(r_status, 'Starbound Loop')

        # Combined Folder + Status
        r_combo = self.client.get(
            reverse('library:dashboard'),
            {'folder': str(folder_sf.pk), 'status': ReadingStatus.ACTIVE},
        )
        self.assertContains(r_combo, 'Starbound Loop')
        self.assertNotContains(r_combo, 'Iron Titan')


class OmniSearchTests(TestCase):
    """Verify debounced HTMX Omni-Search multi-term Q queries, distinctness, and filter composition."""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='search_a', password='StrongPassword123!')
        cls.user_b = User.objects.create_user(username='search_b', password='StrongPassword123!')

        cls.folder_sci = Folder.objects.create(user=cls.user_a, name='Sci-Fi')
        cls.folder_fan = Folder.objects.create(user=cls.user_a, name='Fantasy')

        cls.tag_loop = Tag.objects.create(user=cls.user_a, name='Time Loop')
        cls.tag_loop_alt = Tag.objects.create(user=cls.user_a, name='Loop Mystery')
        cls.tag_hfy = Tag.objects.create(user=cls.user_a, name='HFY')

        cls.e1 = LibraryEntry.objects.create(
            user=cls.user_a,
            custom_title='Mother of Learning',
            original_source_title='mol-raw-archive',
            current_uri='https://www.royalroad.com/fiction/21220/chapter/42',
            chapter_label='Ch. 42',
            status=ReadingStatus.ACTIVE,
            folder=cls.folder_fan,
            notes='Stopped right before the Cyoria invasion finals.',
        )
        cls.e1.tags.add(cls.tag_loop, cls.tag_loop_alt)

        cls.e2 = LibraryEntry.objects.create(
            user=cls.user_a,
            custom_title='First Contact',
            original_source_title='r/HFY Post Series',
            current_uri='https://www.reddit.com/r/HFY/comments/f94rak/ch_100',
            chapter_label='Ch. 100',
            status=ReadingStatus.BINGE_READY,
            folder=cls.folder_sci,
            notes='Great space opera arc on Reddit.',
        )
        cls.e2.tags.add(cls.tag_hfy)

        # Other user's entry with matching domain/title must stay isolated
        LibraryEntry.objects.create(
            user=cls.user_b,
            custom_title='Mother of Learning Private Copy',
            current_uri='https://www.royalroad.com/fiction/21220/chapter/99',
        )

    def test_search_across_domain_original_title_notes_and_distinct_tags(self):
        self.client.force_login(self.user_a)

        # Domain search ("reddit")
        r_reddit = self.client.get(reverse('library:omni_search'), {'q': 'reddit'}, HTTP_HX_REQUEST='true')
        self.assertEqual(r_reddit.status_code, 200)
        self.assertContains(r_reddit, 'First Contact')
        self.assertNotContains(r_reddit, 'Mother of Learning')

        # Original source title search
        r_orig = self.client.get(reverse('library:omni_search'), {'q': 'mol-raw'}, HTTP_HX_REQUEST='true')
        self.assertContains(r_orig, 'Mother of Learning')
        self.assertNotContains(r_orig, 'First Contact')

        # Distinctness: matching two tags containing "Loop" returns Mother of Learning exactly once
        r_distinct = self.client.get(reverse('library:omni_search'), {'q': 'loop'})
        self.assertEqual(r_distinct.context['entries'].count(), 1)
        self.assertNotContains(r_distinct, 'Private Copy')

    def test_multi_term_query_and_active_filter_combination(self):
        self.client.force_login(self.user_a)

        # Multi-term spanning domain ("royalroad") + note ("Cyoria")
        r_multi = self.client.get(
            reverse('library:omni_search'),
            {'q': 'royalroad Cyoria'},
            HTTP_HX_REQUEST='true',
        )
        self.assertContains(r_multi, 'Mother of Learning')
        self.assertNotContains(r_multi, 'First Contact')

        # Combine query + non-matching status returns 0 entries
        r_combo_empty = self.client.get(
            reverse('library:omni_search'),
            {'q': 'royalroad', 'status': ReadingStatus.BINGE_READY},
        )
        self.assertEqual(r_combo_empty.context['entries'].count(), 0)

        # Combine query + matching folder + status returns exact match
        r_combo_hit = self.client.get(
            reverse('library:omni_search'),
            {
                'q': 'reddit space',
                'folder': str(self.folder_sci.pk),
                'status': ReadingStatus.BINGE_READY,
            },
        )
        self.assertEqual(r_combo_hit.context['entries'].count(), 1)
        self.assertContains(r_combo_hit, 'First Contact')


class UxValidationTelemetryTests(TestCase):
    """Verify session-start latency tracking, Usability Feedback submissions, and 60%+ High Utility math."""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='ux_reader_a', password='StrongPassword123!')
        cls.user_b = User.objects.create_user(username='ux_reader_b', password='StrongPassword123!')

    def test_track_resume_latency_and_entry_ownership(self):
        from .models import UsabilityMetric

        entry_a = LibraryEntry.objects.create(
            user=self.user_a,
            custom_title='Latency Story A',
            current_uri='https://royalroad.com/ch1',
        )
        entry_b = LibraryEntry.objects.create(
            user=self.user_b,
            custom_title='Private Story B',
            current_uri='https://royalroad.com/ch2',
        )

        self.client.force_login(self.user_a)
        resp = self.client.post(
            reverse('track_resume_latency'),
            {'session_start_to_resume_ms': '2400', 'entry_id': str(entry_a.pk)},
        )
        self.assertEqual(resp.status_code, 201)
        metric = UsabilityMetric.objects.get(user=self.user_a, entry=entry_a)
        self.assertEqual(metric.session_start_to_resume_ms, 2400)

        # Attempting to associate another user's entry_id must not attach entry_b
        resp_other = self.client.post(
            reverse('track_resume_latency'),
            {'session_start_to_resume_ms': '1800', 'entry_id': str(entry_b.pk)},
        )
        self.assertEqual(resp_other.status_code, 201)
        self.assertFalse(UsabilityMetric.objects.filter(user=self.user_a, entry=entry_b).exists())

    def test_usability_study_high_utility_percentage_and_isolation(self):
        from .models import UsabilityMetric, UtilityRating

        # Simulate 11 study submissions across users (7 HIGH, 3 MODERATE, 1 LOW) + 1 HTMX submission by user_a (= 8/12 = 66.7%)
        for _ in range(7):
            UsabilityMetric.objects.create(
                user=self.user_b,
                utility_rating=UtilityRating.HIGH,
                session_start_to_resume_ms=3000,
                feedback_notes='Confidential User B note',
            )
        for _ in range(3):
            UsabilityMetric.objects.create(
                user=self.user_b,
                utility_rating=UtilityRating.MODERATE,
                session_start_to_resume_ms=4000,
            )
        UsabilityMetric.objects.create(
            user=self.user_b,
            utility_rating=UtilityRating.LOW,
            session_start_to_resume_ms=2000,
        )

        self.client.force_login(self.user_a)
        submit_resp = self.client.post(
            reverse('usability_feedback'),
            {
                'utility_rating': UtilityRating.HIGH,
                'feedback_notes': 'Saved tons of time finding my RoyalRoad chapter.',
                'session_start_to_resume_ms': '3000',
                'from_metrics_page': '1',
            },
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(submit_resp.status_code, 200)
        self.assertIn('closeModal', submit_resp['HX-Trigger'])

        # Verify /ux-metrics/ summary dashboard math and tenancy isolation
        dash_resp = self.client.get(reverse('ux_metrics'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertEqual(dash_resp.context['cohort_total_ratings'], 12)
        self.assertEqual(dash_resp.context['cohort_high_count'], 8)
        self.assertEqual(dash_resp.context['cohort_high_utility_pct'], 66.7)
        self.assertTrue(dash_resp.context['cohort_meets_target'])
        self.assertEqual(dash_resp.context['cohort_avg_resume_seconds'], 3.17)
        self.assertEqual(dash_resp.context['cohort_time_saved_seconds'], 41.83)
        self.assertContains(dash_resp, '66.7%')
        self.assertContains(dash_resp, 'Meets 60%+ Goal')
        self.assertContains(dash_resp, 'Saved tons of time finding my RoyalRoad chapter.')
        # Personal table must NEVER expose User B's private notes
        self.assertNotContains(dash_resp, 'Confidential User B note')


class EndToEndLifecycleIntegrationTests(TestCase):
    """End-to-end integration test covering the complete OmniShelf user lifecycle and a11y audit."""

    def test_full_user_lifecycle_from_signup_to_json_backup_restore(self):
        import json
        import shutil
        import tempfile
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        from .models import UtilityRating

        tmp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=tmp_media):
                # 1. Signup
                signup_resp = self.client.post(
                    reverse('accounts:register'),
                    {
                        'username': 'e2e_reader',
                        'email': 'e2e@example.com',
                        'password1': 'StrongPassword123!',
                        'password2': 'StrongPassword123!',
                    },
                )
                self.assertRedirects(signup_resp, reverse('home'))
                user = User.objects.get(username='e2e_reader')

                # 2. Create Folder & Tag from Taxonomy Sidebar
                self.assertEqual(
                    self.client.post(
                        reverse('library:folder_create'),
                        {'name': 'Web Serials', 'color_hex': '#6366f1'},
                        HTTP_HX_REQUEST='true',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('library:tag_create'),
                        {'name': 'Progression'},
                        HTTP_HX_REQUEST='true',
                    ).status_code,
                    200,
                )
                folder = Folder.objects.get(user=user, name='Web Serials')
                tag = Tag.objects.get(user=user, slug='progression')

                # 3. Add Story with Custom Cover Upload & Alias
                img_buf = BytesIO()
                Image.new('RGB', (120, 160), color=(79, 70, 229)).save(img_buf, format='PNG')
                cover_file = SimpleUploadedFile('e2e-cover.png', img_buf.getvalue(), content_type='image/png')

                create_resp = self.client.post(
                    reverse('library:entry_create'),
                    {
                        'custom_title': 'The Arcane Spire',
                        'original_source_title': 'spire-web-novel-blog',
                        'current_uri': 'https://www.royalroad.com/fiction/500/chapter/41',
                        'chapter_label': 'Ch. 41',
                        'status': ReadingStatus.ACTIVE,
                        'folder': str(folder.pk),
                        'tags': [str(tag.pk)],
                        'custom_cover_image': cover_file,
                        'notes': 'Stopped right before the dungeon boss.',
                    },
                    HTTP_HX_REQUEST='true',
                )
                self.assertEqual(create_resp.status_code, 200)
                entry = LibraryEntry.objects.get(user=user, custom_title='The Arcane Spire')
                self.assertEqual(entry.source_domain, 'royalroad.com')
                self.assertEqual(entry.snapshots.count(), 1)

                # 4. Omni-Search combined with Folder & Status
                search_resp = self.client.get(
                    reverse('library:omni_search'),
                    {
                        'q': 'royalroad dungeon',
                        'folder': str(folder.pk),
                        'status': ReadingStatus.ACTIVE,
                    },
                    HTTP_HX_REQUEST='true',
                )
                self.assertEqual(search_resp.status_code, 200)
                self.assertContains(search_resp, 'The Arcane Spire')

                # 5. Track session-start latency & Launch Deep-Link Resume Viewport
                latency_resp = self.client.post(
                    reverse('track_resume_latency'),
                    {'session_start_to_resume_ms': '2100', 'entry_id': str(entry.pk)},
                )
                self.assertEqual(latency_resp.status_code, 201)

                reader_resp = self.client.get(reverse('reader:viewport', kwargs={'entry_id': entry.pk}))
                self.assertEqual(reader_resp.status_code, 200)
                self.assertContains(reader_resp, 'sandbox="allow-scripts allow-same-origin allow-forms allow-popups"')
                self.assertContains(reader_resp, 'External Tab Fallback')

                # 6. Freeze Snapshot with +1 Chapter & Domain Switch
                freeze_resp = self.client.post(
                    reverse('reader:freeze_snapshot', kwargs={'entry_id': entry.pk}),
                    {
                        'source': 'hud',
                        'uri': 'https://www.reddit.com/r/HFY/comments/e2e/ch_42',
                        'chapter_label': 'Ch. 41',
                        'increment_chapter': '1',
                        'notes': 'Defeated boss, entered floor 5.',
                    },
                    HTTP_HX_REQUEST='true',
                )
                self.assertEqual(freeze_resp.status_code, 200)
                self.assertContains(freeze_resp, 'Snapshot Frozen at Ch. 42')
                entry.refresh_from_db()
                self.assertEqual(entry.chapter_label, 'Ch. 42')
                self.assertEqual(entry.source_domain, 'reddit.com')
                self.assertEqual(entry.snapshots.count(), 2)

                # 7. Submit Usability Study Rating & Check /ux-metrics/
                fb_resp = self.client.post(
                    reverse('usability_feedback'),
                    {'utility_rating': UtilityRating.HIGH, 'feedback_notes': 'Super fast chapter resume!'},
                    HTTP_HX_REQUEST='true',
                )
                self.assertEqual(fb_resp.status_code, 204)
                metrics_resp = self.client.get(reverse('ux_metrics'))
                self.assertEqual(metrics_resp.status_code, 200)
                self.assertContains(metrics_resp, '100.0%')

                # 8. Export JSON Backup & Restore Idempotently into a Fresh Account
                export_resp = self.client.get(reverse('accounts:export_library'))
                self.assertEqual(export_resp.status_code, 200)
                backup_payload = json.loads(export_resp.content.decode('utf-8'))
                self.assertEqual(len(backup_payload['folders']), 1)
                self.assertEqual(len(backup_payload['tags']), 1)
                self.assertEqual(len(backup_payload['entries']), 1)
                self.assertEqual(len(backup_payload['entries'][0]['snapshots']), 2)

                # Switch to a fresh account and import backup twice (verifying idempotency)
                user_restored = User.objects.create_user(
                    username='e2e_restored',
                    password='StrongPassword123!',
                )
                self.client.force_login(user_restored)
                backup_file_1 = SimpleUploadedFile('backup.json', export_resp.content, content_type='application/json')
                imp1 = self.client.post(reverse('accounts:import_library'), {'backup_file': backup_file_1}, follow=True)
                self.assertEqual(imp1.status_code, 200)
                self.assertEqual(LibraryEntry.objects.filter(user=user_restored).count(), 1)
                restored_entry = LibraryEntry.objects.get(user=user_restored)
                self.assertEqual(restored_entry.custom_title, 'The Arcane Spire')
                self.assertEqual(restored_entry.chapter_label, 'Ch. 42')
                self.assertEqual(restored_entry.snapshots.count(), 2)

                backup_file_2 = SimpleUploadedFile('backup.json', export_resp.content, content_type='application/json')
                imp2 = self.client.post(reverse('accounts:import_library'), {'backup_file': backup_file_2}, follow=True)
                self.assertEqual(imp2.status_code, 200)
                self.assertEqual(LibraryEntry.objects.filter(user=user_restored).count(), 1)
        finally:
            shutil.rmtree(tmp_media, ignore_errors=True)

    def test_accessibility_and_modern_web_guidance_invariants(self):
        user = User.objects.create_user(username='a11y_user', password='StrongPassword123!')
        entry = LibraryEntry.objects.create(
            user=user,
            custom_title='Accessible Serial',
            current_uri='https://example.com/ch-1',
            chapter_label='Ch. 1',
        )
        self.client.force_login(user)

        dash = self.client.get(reverse('library:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'href="#main-content"')
        self.assertContains(dash, '<main id="main-content"')
        self.assertContains(dash, '<search ')
        self.assertContains(dash, '<dialog id="omnishelf-modal"')
        self.assertContains(dash, 'integrity="sha384-')
        self.assertContains(dash, 'crossorigin="anonymous"')
        self.assertNotContains(dash, 'role="dialog"')
        self.assertNotContains(dash, 'aria-modal')

        reader = self.client.get(reverse('reader:viewport', kwargs={'entry_id': entry.pk}))
        self.assertEqual(reader.status_code, 200)
        self.assertContains(reader, 'role="toolbar"')
        self.assertContains(reader, 'title="Accessible Serial')
        self.assertNotContains(reader, 'scrolling="no"')


class PerformanceOptimizationTests(TestCase):
    """Verify query budgets, pagination, hx-boost handling, caching, and N+1 prevention."""

    def setUp(self):
        self.user = User.objects.create_user(username='perf_user', password='StrongPassword123!')
        self.folder = Folder.objects.create(user=self.user, name='Fantasy')
        self.tag = Tag.objects.create(user=self.user, name='LitRPG')
        self.entries = []
        for idx in range(28):
            entry = LibraryEntry.objects.create(
                user=self.user,
                custom_title=f'Serial {idx:02d}',
                current_uri=f'https://example.com/serial-{idx}/ch-1',
                chapter_label='Ch. 1',
                folder=self.folder if idx % 2 == 0 else None,
            )
            entry.tags.add(self.tag)
            ReadingSnapshot.objects.create(
                entry=entry,
                uri=entry.current_uri,
                chapter_label='Ch. 1',
            )
            self.entries.append(entry)
        self.client.force_login(self.user)

    def test_dashboard_query_budget_and_pagination(self):
        # 1 user lookup + 2 sidebar (folders, tags) + 1 stats + 1 entries + 1 tags prefetch = 6 queries
        with self.assertNumQueries(6):
            response = self.client.get(reverse('library:dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['entries']), 24)
        self.assertTrue(response.context['has_next'])
        self.assertFalse(response.context['has_previous'])

        # Fast-path HTMX page_only=1 skips sidebar & stats: 1 user + 1 entries + 1 tags prefetch = 3 queries
        with self.assertNumQueries(3):
            page2 = self.client.get(
                reverse('library:dashboard') + '?page=2&page_only=1',
                HTTP_HX_REQUEST='true',
            )
        self.assertEqual(page2.status_code, 200)
        self.assertEqual(len(page2.context['entries']), 4)
        self.assertTrue(page2.context['has_previous'])
        self.assertFalse(page2.context['has_next'])

    def test_boosted_navigation_returns_full_page(self):
        response = self.client.get(
            reverse('library:dashboard'),
            HTTP_HX_REQUEST='true',
            HTTP_HX_BOOSTED='true',
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<!DOCTYPE html>')

    def test_backup_export_has_constant_query_count(self):
        from accounts.backup import export_user_library_json

        # 1 folders + 1 tags + 1 entries(+folder) + 1 prefetch tags + 1 prefetch snapshots = 5 queries
        with self.assertNumQueries(5):
            payload = export_user_library_json(self.user)
        self.assertEqual(len(payload['entries']), 28)
        self.assertEqual(payload['entries'][0]['tag_names'], ['LitRPG'])







