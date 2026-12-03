import json
import uuid
from datetime import datetime, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from library.forms import LibraryEntryForm
from library.models import Folder, LibraryEntry, ReadingSnapshot, ReadingStatus

from .backup import BACKUP_SCHEMA_VERSION, import_user_library_json
from .views import MAX_BACKUP_FILE_BYTES

User = get_user_model()


class CustomUserAuthTests(TestCase):
    """Verify UUID-backed CustomUser model and encapsulated auth workflows."""

    def test_custom_user_uses_uuid_primary_key(self):
        user = User.objects.create_user(
            username='reader1',
            email='reader1@example.com',
            password='StrongPassword123!',
        )
        self.assertIsInstance(user.pk, uuid.UUID)

    def test_register_creates_user_and_logs_in(self):
        response = self.client.post(
            reverse('accounts:register'),
            {
                'username': 'newreader',
                'email': 'newreader@example.com',
                'password1': 'StrongPassword123!',
                'password2': 'StrongPassword123!',
            },
        )
        self.assertRedirects(response, reverse('home'))
        self.assertTrue(User.objects.filter(username='newreader').exists())
        self.assertIn('_auth_user_id', self.client.session)

    def test_login_and_logout_workflow(self):
        User.objects.create_user(
            username='alice',
            email='alice@example.com',
            password='StrongPassword123!',
        )
        login_response = self.client.post(
            reverse('accounts:login'),
            {'username': 'alice', 'password': 'StrongPassword123!'},
        )
        self.assertRedirects(login_response, reverse('home'))
        self.assertIn('_auth_user_id', self.client.session)

        # GET logout should not be allowed (405 Method Not Allowed)
        get_logout = self.client.get(reverse('accounts:logout'))
        self.assertEqual(get_logout.status_code, 405)

        # POST logout signs out cleanly
        post_logout = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(post_logout, reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_invalid_login_renders_error(self):
        response = self.client.post(
            reverse('accounts:login'),
            {'username': 'nonexistent', 'password': 'wrongpassword'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please enter a correct username and password')

    def test_logout_requires_authentication(self):
        response = self.client.post(reverse('accounts:logout'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response.url)

    def test_login_blocks_external_open_redirect(self):
        User.objects.create_user(
            username='safe_user',
            email='safe@example.com',
            password='StrongPassword123!',
        )
        response = self.client.post(
            f"{reverse('accounts:login')}?next=https://evil.example.com/phish",
            {'username': 'safe_user', 'password': 'StrongPassword123!'},
        )
        self.assertRedirects(response, reverse('home'))

    def test_login_allows_relative_next_redirect(self):
        User.objects.create_user(
            username='rel_user',
            email='rel@example.com',
            password='StrongPassword123!',
        )
        target = reverse('accounts:settings')
        response = self.client.post(
            f"{reverse('accounts:login')}?next={target}",
            {'username': 'rel_user', 'password': 'StrongPassword123!'},
        )
        self.assertRedirects(response, target)

    def test_password_change_updates_password_and_preserves_session(self):
        user = User.objects.create_user(
            username='pw_user',
            email='pw@example.com',
            password='OldStrongPassword123!',
        )
        self.client.force_login(user)

        bad_resp = self.client.post(
            reverse('accounts:password_change'),
            {
                'old_password': 'WrongPassword123!',
                'new_password1': 'NewStrongPassword456!',
                'new_password2': 'NewStrongPassword456!',
            },
        )
        self.assertEqual(bad_resp.status_code, 400)

        ok_resp = self.client.post(
            reverse('accounts:password_change'),
            {
                'old_password': 'OldStrongPassword123!',
                'new_password1': 'NewStrongPassword456!',
                'new_password2': 'NewStrongPassword456!',
            },
        )
        self.assertRedirects(ok_resp, reverse('accounts:settings'))
        user.refresh_from_db()
        self.assertTrue(user.check_password('NewStrongPassword456!'))
        self.assertIn('_auth_user_id', self.client.session)


class DataSovereigntyBackupTests(TestCase):
    """Verify JSON library export and import endpoints."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='backup_user',
            email='backup@example.com',
            password='StrongPassword123!',
        )

    def test_export_requires_authentication(self):
        response = self.client.get(reverse('accounts:export_library'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response.url)

    def test_export_and_import_roundtrip(self):
        self.client.force_login(self.user)
        export_resp = self.client.get(reverse('accounts:export_library'))
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(export_resp['Content-Type'], 'application/json')

        data = json.loads(export_resp.content.decode('utf-8'))
        self.assertEqual(data['schema_version'], BACKUP_SCHEMA_VERSION)
        self.assertEqual(data['user']['username'], 'backup_user')
        self.assertEqual(data['user']['id'], str(self.user.pk))

        uploaded = SimpleUploadedFile(
            'backup.json',
            export_resp.content,
            content_type='application/json',
        )
        import_resp = self.client.post(
            reverse('accounts:import_library'),
            {'backup_file': uploaded},
            follow=True,
        )
        self.assertEqual(import_resp.status_code, 200)
        self.assertContains(import_resp, 'Backup restored:')

    def test_import_rejects_invalid_json_schema(self):
        self.client.force_login(self.user)
        bad_file = SimpleUploadedFile(
            'bad.json',
            b'{"schema_version": "unknown"}',
            content_type='application/json',
        )
        resp = self.client.post(
            reverse('accounts:import_library'),
            {'backup_file': bad_file},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Import failed:')

    def test_import_rejects_unsafe_uris_sanitizes_fields_and_restores_timestamps(self):
        saved_last_read = datetime(2025, 6, 15, 12, 30, 0, tzinfo=dt_timezone.utc)
        saved_snap_dt = datetime(2025, 6, 10, 8, 0, 0, tzinfo=dt_timezone.utc)
        payload = {
            'schema_version': BACKUP_SCHEMA_VERSION,
            'folders': [{'name': 'Sci-Fi', 'color_hex': 'not-a-hex'}],
            'tags': [{'name': 'Space', 'color_hex': '#10b981'}],
            'entries': [
                {
                    'custom_title': 'XSS Attempt',
                    'current_uri': 'javascript:alert(1)',
                },
                {
                    'custom_title': 'Valid Story',
                    'current_uri': 'https://example.com/ch-10',
                    'custom_cover_url': 'javascript:alert(2)',
                    'status': 'BOGUS_STATUS',
                    'folder_name': 'Sci-Fi',
                    'tag_names': ['Space'],
                    'last_read_at': saved_last_read.isoformat(),
                    'snapshots': [
                        {'uri': 'javascript:alert(3)', 'chapter_label': 'Bad'},
                        {
                            'uri': 'https://example.com/ch-9',
                            'chapter_label': 'Ch. 9',
                            'created_at': saved_snap_dt.isoformat(),
                        },
                    ],
                },
            ],
        }

        stats = import_user_library_json(self.user, payload)
        self.assertEqual(stats['entries_created'], 1)
        self.assertEqual(stats['entries_invalid'], 1)

        folder = Folder.objects.get(user=self.user, name='Sci-Fi')
        self.assertEqual(folder.color_hex, '#6366f1')

        entry = LibraryEntry.objects.get(user=self.user, custom_title='Valid Story')
        self.assertEqual(entry.custom_cover_url, '')
        self.assertEqual(entry.status, ReadingStatus.ACTIVE)
        self.assertEqual(entry.last_read_at, saved_last_read)

        snaps = list(ReadingSnapshot.objects.filter(entry=entry))
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0].uri, 'https://example.com/ch-9')
        self.assertEqual(snaps[0].created_at, saved_snap_dt)

    def test_import_rejects_oversized_file(self):
        self.client.force_login(self.user)
        oversized = SimpleUploadedFile(
            'huge.json',
            b'a' * (MAX_BACKUP_FILE_BYTES + 10),
            content_type='application/json',
        )
        resp = self.client.post(
            reverse('accounts:import_library'),
            {'backup_file': oversized},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'exceeds the 5 MB limit')

    @override_settings(ALLOW_LOCAL_MEDIA_UPLOADS=False)
    def test_entry_form_hides_local_cover_upload_on_serverless(self):
        form = LibraryEntryForm(user=self.user)
        self.assertNotIn('custom_cover_image', form.fields)
        self.assertNotIn('clear_cover_image', form.fields)
        self.assertIn('custom_cover_url', form.fields)
