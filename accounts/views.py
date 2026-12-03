import json

from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .backup import export_user_library_json, import_user_library_json
from .forms import (
    OmniShelfAuthenticationForm,
    OmniShelfPasswordChangeForm,
    OmniShelfUserCreationForm,
)

MAX_BACKUP_FILE_BYTES = 5 * 1024 * 1024  # 5 MB safety limit for JSON backup imports


def register_view(request):
    """Register a new CustomUser and log them in immediately."""
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = OmniShelfUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f'Welcome to OmniShelf, {user.username}!')
            return redirect('home')
    else:
        form = OmniShelfUserCreationForm()

    return render(request, 'accounts/register.html', {'form': form})


def login_view(request):
    """Authenticate an existing CustomUser."""
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = OmniShelfAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f'Welcome back, {user.username}.')
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(
                url=next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect('home')
    else:
        form = OmniShelfAuthenticationForm(request)

    return render(request, 'accounts/login.html', {'form': form})


@login_required
@require_POST
def logout_view(request):
    """Sign out the current user via POST request."""
    logout(request)
    messages.info(request, 'You have been signed out.')
    return redirect('home')


@login_required
def settings_view(request):
    """Account settings, password management, and Data Sovereignty backup/restore center."""
    password_form = OmniShelfPasswordChangeForm(user=request.user)
    return render(
        request,
        'accounts/settings.html',
        {'password_form': password_form},
    )


@login_required
@require_POST
def password_change_view(request):
    """Allow an authenticated user to change their password without logging out."""
    password_form = OmniShelfPasswordChangeForm(user=request.user, data=request.POST)
    if password_form.is_valid():
        user = password_form.save()
        update_session_auth_hash(request, user)
        messages.success(request, 'Your password has been updated.')
        return redirect('accounts:settings')
    return render(
        request,
        'accounts/settings.html',
        {'password_form': password_form},
        status=400,
    )


@login_required
def export_library_view(request):
    """Export the authenticated user's library metadata as a timestamped JSON file."""
    data = export_user_library_json(request.user)
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f'omnishelf_backup_{request.user.username}_{timestamp}.json'
    response = HttpResponse(
        json.dumps(data, indent=2),
        content_type='application/json',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_POST
def import_library_view(request):
    """Import a portable JSON backup file without duplicating records."""
    uploaded_file = request.FILES.get('backup_file')
    if not uploaded_file:
        messages.error(request, 'Please select a JSON backup file to import.')
        return redirect('accounts:settings')

    if uploaded_file.size is not None and uploaded_file.size > MAX_BACKUP_FILE_BYTES:
        messages.error(request, 'Import failed: Backup file exceeds the 5 MB limit.')
        return redirect('accounts:settings')

    try:
        raw_bytes = uploaded_file.read(MAX_BACKUP_FILE_BYTES + 1)
        if len(raw_bytes) > MAX_BACKUP_FILE_BYTES:
            raise ValueError('Backup file exceeds the 5 MB limit.')
        payload = json.loads(raw_bytes.decode('utf-8'))
        stats = import_user_library_json(request.user, payload)
        invalid_note = (
            f", {stats['entries_invalid']} invalid entries skipped"
            if stats.get('entries_invalid')
            else ''
        )
        messages.success(
            request,
            f"Backup restored: {stats['entries_created']} entries, "
            f"{stats['folders_created']} folders, {stats['tags_created']} tags added "
            f"({stats['entries_skipped']} duplicates skipped{invalid_note}).",
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        messages.error(request, f'Import failed: {exc}')

    return redirect('accounts:settings')
