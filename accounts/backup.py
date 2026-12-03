import re
from urllib.parse import urlparse

from django.apps import apps
from django.utils import timezone
from django.utils.dateparse import parse_datetime


BACKUP_SCHEMA_VERSION = 'omnishelf_backup_v1'
_HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def _is_safe_http_url(value: str) -> bool:
    """Return True only for absolute http(s) URLs with a non-empty network location."""
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2000:
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in ('http', 'https') and bool(parsed.netloc)


def _sanitize_hex_color(value: str, default: str = '#6366f1') -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if _HEX_COLOR_RE.match(cleaned):
            return cleaned
    return default


def _parse_aware_datetime(value):
    """Parse an ISO-8601 datetime string into a timezone-aware datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    dt = parse_datetime(value.strip())
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _get_model_if_exists(app_label: str, model_name: str):
    try:
        return apps.get_model(app_label, model_name)
    except LookupError:
        return None


def export_user_library_json(user) -> dict:
    """Serialize user profile and library metadata/URI history into a portable dict."""
    folders_data = []
    tags_data = []
    entries_data = []

    Folder = _get_model_if_exists('library', 'Folder')
    Tag = _get_model_if_exists('library', 'Tag')
    LibraryEntry = _get_model_if_exists('library', 'LibraryEntry')

    if Folder is not None:
        for folder in Folder.objects.filter(user=user).order_by('sort_order', 'name'):
            folders_data.append({
                'name': folder.name,
                'icon': getattr(folder, 'icon', ''),
                'color_hex': getattr(folder, 'color_hex', ''),
                'sort_order': getattr(folder, 'sort_order', 0),
            })

    if Tag is not None:
        for tag in Tag.objects.filter(user=user).order_by('name'):
            tags_data.append({
                'name': tag.name,
                'slug': tag.slug,
                'color_hex': getattr(tag, 'color_hex', ''),
            })

    if LibraryEntry is not None:
        for entry in LibraryEntry.objects.filter(user=user).prefetch_related('tags', 'snapshots'):
            snapshots_data = []
            if hasattr(entry, 'snapshots'):
                for snap in entry.snapshots.all().order_by('created_at'):
                    snapshots_data.append({
                        'uri': snap.uri,
                        'chapter_label': getattr(snap, 'chapter_label', ''),
                        'notes': getattr(snap, 'notes', ''),
                        'created_at': snap.created_at.isoformat() if snap.created_at else None,
                    })
            entries_data.append({
                'custom_title': entry.custom_title,
                'original_source_title': entry.original_source_title,
                'custom_cover_url': entry.custom_cover_url,
                'current_uri': entry.current_uri,
                'source_domain': entry.source_domain,
                'chapter_label': entry.chapter_label,
                'status': entry.status,
                'folder_name': entry.folder.name if entry.folder else None,
                'tag_names': list(entry.tags.values_list('name', flat=True)),
                'notes': entry.notes,
                'last_read_at': entry.last_read_at.isoformat() if entry.last_read_at else None,
                'snapshots': snapshots_data,
            })

    return {
        'schema_version': BACKUP_SCHEMA_VERSION,
        'exported_at': timezone.now().isoformat(),
        'user': {
            'id': str(user.pk),
            'username': user.username,
            'email': user.email,
        },
        'folders': folders_data,
        'tags': tags_data,
        'entries': entries_data,
    }


def import_user_library_json(user, payload: dict) -> dict:
    """Safely restore folders, tags, and library entries without duplicating records."""
    if not isinstance(payload, dict) or payload.get('schema_version') != BACKUP_SCHEMA_VERSION:
        raise ValueError('Unsupported or invalid OmniShelf backup JSON format.')

    folders_payload = payload.get('folders', [])
    tags_payload = payload.get('tags', [])
    entries_payload = payload.get('entries', [])
    if not all(isinstance(section, list) for section in (folders_payload, tags_payload, entries_payload)):
        raise ValueError('Backup sections (folders, tags, entries) must be lists.')

    stats = {
        'folders_created': 0,
        'tags_created': 0,
        'entries_created': 0,
        'entries_skipped': 0,
        'entries_invalid': 0,
    }

    Folder = _get_model_if_exists('library', 'Folder')
    Tag = _get_model_if_exists('library', 'Tag')
    LibraryEntry = _get_model_if_exists('library', 'LibraryEntry')
    ReadingSnapshot = _get_model_if_exists('library', 'ReadingSnapshot')

    valid_statuses = set()
    if LibraryEntry is not None:
        status_field = LibraryEntry._meta.get_field('status')
        valid_statuses = {choice[0] for choice in status_field.choices}

    folder_map = {}
    if Folder is not None:
        for item in folders_payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or '').strip()[:80]
            if not name:
                continue
            raw_sort = item.get('sort_order', 0)
            try:
                sort_order = max(0, int(raw_sort))
            except (TypeError, ValueError):
                sort_order = 0
            folder, created = Folder.objects.get_or_create(
                user=user,
                name=name,
                defaults={
                    'icon': str(item.get('icon') or '')[:32],
                    'color_hex': _sanitize_hex_color(item.get('color_hex', '')),
                    'sort_order': sort_order,
                },
            )
            folder_map[name] = folder
            if created:
                stats['folders_created'] += 1

    tag_map = {}
    if Tag is not None:
        for item in tags_payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or '').strip()[:50]
            if not name:
                continue
            tag, created = Tag.objects.get_or_create(
                user=user,
                name=name,
                defaults={'color_hex': _sanitize_hex_color(item.get('color_hex', ''))},
            )
            tag_map[name] = tag
            if created:
                stats['tags_created'] += 1

    if LibraryEntry is not None:
        for item in entries_payload:
            if not isinstance(item, dict):
                stats['entries_invalid'] += 1
                continue
            current_uri = str(item.get('current_uri') or '').strip()
            custom_title = str(item.get('custom_title') or '').strip()[:255]
            if not custom_title or not _is_safe_http_url(current_uri):
                stats['entries_invalid'] += 1
                continue

            if LibraryEntry.objects.filter(user=user, current_uri=current_uri).exists():
                stats['entries_skipped'] += 1
                continue

            raw_cover_url = str(item.get('custom_cover_url') or '').strip()
            safe_cover_url = raw_cover_url if _is_safe_http_url(raw_cover_url) else ''

            raw_status = str(item.get('status') or 'ACTIVE').strip().upper()
            safe_status = raw_status if (not valid_statuses or raw_status in valid_statuses) else 'ACTIVE'

            restored_last_read = _parse_aware_datetime(item.get('last_read_at'))

            folder_obj = folder_map.get(item.get('folder_name'))
            create_kwargs = {
                'user': user,
                'custom_title': custom_title,
                'original_source_title': str(item.get('original_source_title') or '')[:255],
                'custom_cover_url': safe_cover_url,
                'current_uri': current_uri,
                'chapter_label': str(item.get('chapter_label') or '')[:120],
                'status': safe_status,
                'folder': folder_obj,
                'notes': str(item.get('notes') or ''),
            }
            if restored_last_read is not None:
                create_kwargs['last_read_at'] = restored_last_read

            entry = LibraryEntry.objects.create(**create_kwargs)

            tag_names = item.get('tag_names', [])
            if isinstance(tag_names, list):
                for tag_name in tag_names:
                    if tag_name in tag_map:
                        entry.tags.add(tag_map[tag_name])

            if ReadingSnapshot is not None:
                snapshots = item.get('snapshots', [])
                if isinstance(snapshots, list):
                    for snap in snapshots:
                        if not isinstance(snap, dict):
                            continue
                        snap_uri = str(snap.get('uri') or '').strip()
                        if not _is_safe_http_url(snap_uri):
                            continue
                        snap_obj, snap_created = ReadingSnapshot.objects.get_or_create(
                            entry=entry,
                            uri=snap_uri,
                            chapter_label=str(snap.get('chapter_label') or '')[:120],
                            defaults={'notes': str(snap.get('notes') or '')},
                        )
                        if snap_created:
                            restored_snap_dt = _parse_aware_datetime(snap.get('created_at'))
                            if restored_snap_dt is not None:
                                ReadingSnapshot.objects.filter(pk=snap_obj.pk).update(
                                    created_at=restored_snap_dt
                                )

            stats['entries_created'] += 1

    return stats

