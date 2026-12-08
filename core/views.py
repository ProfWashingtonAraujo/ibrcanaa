import logging
from decimal import Decimal
from urllib.parse import urlencode
from datetime import timedelta
from io import BytesIO

from cloudinary.exceptions import Error as CloudinaryError
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.utils import OperationalError, ProgrammingError
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST
from django.urls import reverse
from django.utils import timezone
from dal import autocomplete

from .bible import BIBLE_BOOKS, TRANSLATION, get_book, get_chapter, get_daily_verse, get_passage, parse_reference, search_text
from .portal import SERVICE_SCHEDULE, birthdays, week_program
from .reading_plan import PLAN_DAYS, day_readings, next_open_day, readers_count, standing
from .charts import membership_tenure_chart, reports_chart
from .forms import BibleNoteForm, BookForm, ChurchAboutPageForm, ChurchHistoryPageForm, ContactLeadForm, CourseEvaluationForm, CourseForm, EventForm, LessonForm, LoginForm, MemberForm, MembershipApplicationForm, MembershipCandidateForm, MinistryForm, PastorWordForm, ReadingPlanSettingsForm, UserAccountForm
from .models import youtube_video_id
from .models import AccessProfile, BibleFavorite, BibleNote, BibleReadingProgress, Book, ChurchAboutPage, ChurchHistoryPage, ContactLead, Course, CourseEvaluation, Event, Lesson, LessonProgress, Member, MembershipApplication, Ministry, PastorWord, ReadingPlanSettings
from .youtube import home_videos
from tesouraria.models import Kind, Movement, Status
from tesouraria.permissions import landing_url
from .permissions import (
    can_manage_users,
    is_panel_user,
    is_pastor,
    pastor_required,
    staff_required,
    user_manager_required,
)


logger = logging.getLogger(__name__)


EVENT_COLORS = {
    Event.Classification.SERVICE: '#2752b3',
    Event.Classification.SUNDAY_SCHOOL: '#e67e22',
    Event.Classification.CONFERENCE: '#8b5e3c',
    Event.Classification.SMALL_GROUP: '#9b72cf',
    Event.Classification.CHOIR_REHEARSAL: '#1f8a70',
    Event.Classification.ORCHESTRA_REHEARSAL: '#b8456b',
    Event.Classification.FELLOWSHIP: '#c99a1a',
    Event.Classification.EXCHANGE: '#0b86a8',
}
DEFAULT_EVENT_COLOR = '#68758d'
YOUTUBE_CHANNEL_URL = 'https://www.youtube.com/@ibrcanaa'


# Programação semanal exibida na tábua de horários e na seção de visita.
# `weekday` segue date.weekday(): segunda = 0 ... domingo = 6.
PUBLIC_HOME_FALLBACKS = {
    'church_about_page': {
        'eyebrow': 'Nossa igreja',
        'heading': 'Conteúdo temporariamente indisponível.',
        'intro': 'Estamos restaurando as informações desta seção. Enquanto isso, seguimos com a programação normal da igreja.',
        'highlight_1_title': 'Ensino que transforma',
        'highlight_1_text': 'Conteúdo bíblico aplicado à vida, à família e ao serviço cristão.',
        'highlight_2_title': 'Relacionamentos que acolhem',
        'highlight_2_text': 'Uma comunidade preparada para caminhar ao seu lado em cada estação.',
        'highlight_3_title': 'Serviço com propósito',
        'highlight_3_text': 'Ministérios para desenvolver dons e impactar pessoas dentro e fora da igreja.',
        'spotify_embed_url': '',
    },
    'church_history_page': {
        'eyebrow': 'Histórico da igreja',
        'heading': 'Histórico temporariamente indisponível.',
        'intro': 'Estamos restaurando os registros desta seção. O restante do site segue disponível.',
        'photo_1_url': '',
        'photo_2_url': '',
        'photo_3_url': '',
        'milestone_1_title': 'Fundação',
        'milestone_1_text': 'A igreja nasceu do desejo de cultivar uma comunidade centrada em Cristo e comprometida com a Palavra.',
        'milestone_2_title': 'Crescimento',
        'milestone_2_text': 'A família da fé se expandiu com novos ministérios, discipulado e presença ativa na cidade.',
        'milestone_3_title': 'Hoje',
        'milestone_3_text': 'Seguimos servindo com ensino, adoração, ação social e cuidado pastoral contínuo.',
    },
}


def _pinned_video():
    """Vídeo fixo do destaque, editável em "Nossa igreja". `None` se vazio ou inválido."""
    try:
        page, _ = ChurchAboutPage.objects.get_or_create(site_key='about')
        url, title = page.featured_video_url, page.featured_video_title
    except (OperationalError, ProgrammingError):
        url, title = '', ''
    video_id = youtube_video_id(url)
    if not video_id:
        return None
    return {
        'video_id': video_id,
        'title': (title or '').strip() or 'Vídeo em destaque',
        'channel_title': 'Igreja Batista Regular Canaã',
        'published': None,
    }


def _build_youtube_response(request):
    youtube = home_videos(_pinned_video())
    response = JsonResponse({
        'channel': {
            'name': 'Igreja Batista Regular Canaã',
            'url': YOUTUBE_CHANNEL_URL,
        },
        'live': youtube['live'],
        'videos': youtube['videos'],
    })
    if request.headers.get('Origin') == 'https://profwashingtonaraujo.github.io':
        response['Access-Control-Allow-Origin'] = 'https://profwashingtonaraujo.github.io'
        response['Vary'] = 'Origin'
    return response


class MemberAutocomplete(autocomplete.Select2QuerySetView):
    def get_queryset(self):
        if not can_manage_users(self.request.user):
            return Member.objects.none()
        queryset = Member.objects.select_related('user').filter(user__isnull=True)
        if self.q:
            queryset = queryset.filter(Q(name__icontains=self.q) | Q(email__icontains=self.q))
        return queryset


def home(request):
    from swingtime.models import Occurrence

    form = ContactLeadForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        # Honeypot preenchido: provável robô. Finge sucesso e não grava nada.
        if not form.cleaned_data.get('website'):
            form.save()
        return redirect('contact_thanks')
    try:
        next_occurrence = Occurrence.objects.select_related('event', 'event__church_event').filter(
            start_time__gte=timezone.now(),
            event__church_event__isnull=False,
        ).first()
        church_about_page, _ = ChurchAboutPage.objects.get_or_create(site_key='about')
        church_history_page, _ = ChurchHistoryPage.objects.get_or_create(site_key='history')
        public_ministries = list(Ministry.objects.all())
        pastor_books = list(Book.objects.filter(is_available=True).order_by('sort_order', 'title')[:3])
    except (OperationalError, ProgrammingError):
        next_occurrence = None
        church_about_page = PUBLIC_HOME_FALLBACKS['church_about_page']
        church_history_page = PUBLIC_HOME_FALLBACKS['church_history_page']
        public_ministries = []
        pastor_books = []
    spotify = None if isinstance(church_about_page, dict) else church_about_page.spotify_card
    youtube = home_videos(_pinned_video())
    today = timezone.localdate()
    return render(request, 'core/home.html', {
        'form': form,
        'next_occurrence': next_occurrence,
        'public_ministries': public_ministries,
        'pastor_books': pastor_books,
        'church_about_page': church_about_page,
        'spotify': spotify,
        'church_history_page': church_history_page,
        'daily_verse': get_daily_verse(timezone.localdate()),
        'youtube_videos': youtube['videos'],
        'youtube_live': youtube['live'],
        'youtube_channel_url': YOUTUBE_CHANNEL_URL,
        'service_schedule': [
            {**item, 'is_today': item['weekday'] == today.weekday()} for item in SERVICE_SCHEDULE
        ],
    })


def bookstore(request):
    books = Book.objects.filter(is_available=True).order_by('sort_order', 'title')
    featured_books = books.filter(is_featured=True)
    return render(request, 'core/bookstore.html', {
        'books': books,
        'featured_books': featured_books,
    })
def church_history(request):
    page, _ = ChurchHistoryPage.objects.get_or_create(site_key='history')
    return render(request, 'core/church_history.html', {'page': page})


@staff_required
def institutional_content(request):
    plan_settings = ReadingPlanSettings.load()
    about_page, _ = ChurchAboutPage.objects.get_or_create(site_key='about')
    history_page, _ = ChurchHistoryPage.objects.get_or_create(site_key='history')
    return render(request, 'core/institutional_content.html', {
        'about_page': about_page,
        'history_page': history_page,
        'pastor_words': PastorWord.objects.all()[:6],
        'current_pastor_word': PastorWord.current(),
        'today_date': timezone.localdate(),
        'word_status': PastorWord.staleness(),
        'plan_settings': plan_settings,
        'plan_church_day': plan_settings.church_day(),
        'plan_readers_today': readers_count(plan_settings.church_day()) if plan_settings.church_day() else 0,
    })


@staff_required
def reading_plan_settings(request):
    instance = ReadingPlanSettings.load()
    form = ReadingPlanSettingsForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Plano de leitura da igreja atualizado.')
        return redirect('institutional_content')
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Plano de leitura da igreja',
        'back_url': 'institutional_content',
    })


@staff_required
def pastor_word_form(request, pk=None):
    instance = get_object_or_404(PastorWord, pk=pk) if pk else None
    form = PastorWordForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Palavra do Pastor salva com sucesso.')
        return redirect('institutional_content')
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar palavra do Pastor' if instance else 'Nova palavra do Pastor',
        'back_url': 'institutional_content',
    })


@staff_required
def pastor_word_delete(request, pk):
    word = get_object_or_404(PastorWord, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    word.delete()
    messages.success(request, 'Palavra do Pastor excluída.')
    return redirect('institutional_content')


@staff_required
def church_about_edit(request):
    instance, _ = ChurchAboutPage.objects.get_or_create(site_key='about')
    form = ChurchAboutPageForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Conteúdo de Nossa igreja salvo com sucesso.')
        return redirect('institutional_content')
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar Nossa igreja',
        'back_url': 'institutional_content',
    })


@staff_required
def church_history_edit(request):
    instance, _ = ChurchHistoryPage.objects.get_or_create(site_key='history')
    form = ChurchHistoryPageForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Conteúdo do Histórico salvo com sucesso.')
        return redirect('institutional_content')
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar Histórico',
        'back_url': 'institutional_content',
    })


def public_youtube_videos_feed(request):
    response = _build_youtube_response(request)
    response['Cache-Control'] = 'public, max-age=30'
    return response


def public_ministry_feed(request):
    response = JsonResponse([
        {
            'name': ministry.name,
            'description': ministry.description,
            'status': ministry.status,
            'statusLabel': ministry.get_status_display(),
        }
        for ministry in Ministry.objects.all()
    ], safe=False)
    if request.headers.get('Origin') == 'https://profwashingtonaraujo.github.io':
        response['Access-Control-Allow-Origin'] = 'https://profwashingtonaraujo.github.io'
    return response


def public_daily_verse(request):
    response = JsonResponse(get_daily_verse(timezone.localdate()))
    if request.headers.get('Origin') == 'https://profwashingtonaraujo.github.io':
        response['Access-Control-Allow-Origin'] = 'https://profwashingtonaraujo.github.io'
    response['Cache-Control'] = 'public, max-age=3600'
    return response


def public_event_feed(request):
    from swingtime.models import Occurrence

    try:
        range_start = timezone.datetime.fromisoformat(request.GET['start'])
        range_end = timezone.datetime.fromisoformat(request.GET['end'])
    except (KeyError, ValueError):
        return JsonResponse({'error': 'Período inválido.'}, status=400)

    occurrences = Occurrence.objects.select_related('event', 'event__church_event').filter(
        start_time__lt=range_end,
        end_time__gt=range_start,
        event__church_event__isnull=False,
    )
    return JsonResponse([
        {
            'id': str(occurrence.pk),
            'title': occurrence.event.title,
            'start': occurrence.start_time.isoformat(),
            'end': occurrence.end_time.isoformat(),
            'backgroundColor': EVENT_COLORS.get(occurrence.event.church_event.kind, DEFAULT_EVENT_COLOR),
            'borderColor': EVENT_COLORS.get(occurrence.event.church_event.kind, DEFAULT_EVENT_COLOR),
            'extendedProps': {
                'kind': occurrence.event.church_event.kind,
                'location': occurrence.event.church_event.location,
                'description': occurrence.event.church_event.description or 'Programação da comunidade.',
            },
        }
        for occurrence in occurrences
    ], safe=False)


def contact_thanks(request):
    return render(request, 'core/contact_thanks.html')


def login_view(request):
    if request.user.is_authenticated:
        return redirect(landing_url(request.user))
    form = LoginForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        login(request, user)
        return redirect(landing_url(user))
    return render(request, 'core/login.html', {'form': form})


@login_required
def logout_view(request):
    if request.method == 'POST':
        logout(request)
        return redirect('home')
    return HttpResponseForbidden('Use POST para sair.')


def dashboard_context(user=None):
    active_statuses = [Member.Status.ACTIVE, Member.Status.LEADERSHIP]
    members = Member.objects.prefetch_related('ministries')
    church_entry_dates = list(
        members.exclude(church_entry_date=None).values_list('church_entry_date', flat=True)
    )
    average_church_years = (
        round(sum((timezone.localdate() - entry_date).days for entry_date in church_entry_dates) / 365.2425 / len(church_entry_dates), 1)
        if church_entry_dates else 0
    )
    context = {
        'member_count': members.count(),
        'active_count': members.filter(status__in=active_statuses).count(),
        'visitor_count': members.filter(status__in=[Member.Status.VISITOR, Member.Status.NEW]).count(),
        'average_church_years': average_church_years,
        'journey_count': len(church_entry_dates),
        'event_count': Event.objects.count(),
        'upcoming_events': Event.objects.filter(starts_at__gte=timezone.now())[:4],
    }
    return context


def _whatsapp_url(raw):
    """Link wa.me a partir de um telefone livre. Sem dígitos suficientes, devolve ''."""
    digits = ''.join(ch for ch in raw or '' if ch.isdigit())
    if len(digits) in (10, 11):
        digits = '55' + digits
    return f'https://wa.me/{digits}' if len(digits) >= 12 else ''


def upcoming_birthdays(today=None, days=7):
    """Membros que fazem aniversário nos próximos `days` dias (hoje incluso)."""
    today = today or timezone.localdate()
    found = []
    for member in Member.objects.exclude(birth_date=None).only('id', 'name', 'birth_date'):
        try:
            next_birthday = member.birth_date.replace(year=today.year)
        except ValueError:  # 29/02 em ano não bissexto
            next_birthday = member.birth_date.replace(year=today.year, day=28)
        if next_birthday < today:
            try:
                next_birthday = member.birth_date.replace(year=today.year + 1)
            except ValueError:
                next_birthday = member.birth_date.replace(year=today.year + 1, day=28)
        delta = (next_birthday - today).days
        if delta <= days:
            found.append({'member': member, 'date': next_birthday, 'days': delta, 'age': next_birthday.year - member.birth_date.year})
    return sorted(found, key=lambda item: (item['days'], item['member'].name))


@staff_required
def dashboard(request):
    context = dashboard_context(request.user)
    context['recent_members'] = Member.objects.prefetch_related('ministries')[:5]
    context['membership_chart'] = membership_tenure_chart(Member.objects.all())
    pending = ContactLead.objects.filter(contacted=False)
    context['pastor_word_status'] = PastorWord.staleness()
    context['pending_contacts_count'] = pending.count()
    context['pending_contacts'] = [
        {'lead': lead, 'whatsapp_url': _whatsapp_url(lead.whatsapp)} for lead in pending.order_by('created_at')[:5]
    ]
    context['birthdays'] = upcoming_birthdays()
    if is_pastor(request.user):
        reviews = MembershipApplication.objects.filter(status=MembershipApplication.Status.REVIEW)
        context['applications_review_count'] = reviews.count()
        context['applications_review'] = reviews.order_by('updated_at')[:5]
    return render(request, 'core/dashboard.html', context)


@staff_required
@require_POST
def contact_mark_done(request, pk):
    lead = get_object_or_404(ContactLead, pk=pk)
    lead.contacted = True
    lead.save(update_fields=['contacted'])
    messages.success(request, f'Contato de {lead.name} marcado como atendido.')
    return redirect('dashboard')


@staff_required
def admin_search(request):
    query = request.GET.get('q', '').strip()[:80]
    results = []
    if len(query) >= 2:
        groups = [
            ('Pessoas', Member.objects.filter(Q(name__icontains=query) | Q(email__icontains=query) | Q(phone__icontains=query))[:8],
             lambda m: (m.name, m.get_status_display(), reverse('member_detail', args=[m.pk]))),
            ('Ministérios', Ministry.objects.filter(Q(name__icontains=query) | Q(leader_name__icontains=query))[:8],
             lambda m: (m.name, m.leader_name, reverse('ministry_detail', args=[m.pk]))),
            ('Eventos', Event.objects.filter(Q(title__icontains=query) | Q(location__icontains=query))[:8],
             lambda e: (e.title, timezone.localtime(e.starts_at).strftime('%d/%m/%Y %H:%M'), reverse('event_edit', args=[e.pk]))),
            ('Cursos', Course.objects.filter(Q(title__icontains=query) | Q(instructor__icontains=query))[:8],
             lambda c: (c.title, c.instructor, reverse('course_manage', args=[c.pk]))),
            ('Publicações', Book.objects.filter(Q(title__icontains=query) | Q(author_name__icontains=query))[:8],
             lambda b: (b.title, b.author_name, reverse('book_edit', args=[b.pk]))),
        ]
        for title, queryset, describe in groups:
            items = [dict(zip(('title', 'detail', 'url'), describe(obj))) for obj in queryset]
            if items:
                results.append({'title': title, 'items': items})
    return render(request, 'core/admin_search.html', {
        'query': query,
        'search_query': query,
        'results': results,
        'too_short': bool(query) and len(query) < 2,
    })


MEMBER_TAB_LABELS = {
    Member.Status.ACTIVE: 'Ativos',
    Member.Status.LEADERSHIP: 'Liderança',
    Member.Status.NEW: 'Novos',
    Member.Status.VISITOR: 'Visitantes',
    Member.Status.AWAY: 'Afastados',
}


def _member_whatsapp(member):
    return _whatsapp_url(member.phone or member.home_phone or member.work_phone)


def _age_on(birth_date, today=None):
    today = today or timezone.localdate()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


@staff_required
def members(request):
    context = dashboard_context(request.user)
    members_query = Member.objects.prefetch_related('ministries')
    search = request.GET.get('q', '').strip()
    selected_status = request.GET.get('status', '').strip()
    selected_ministry = request.GET.get('ministry', '').strip()
    if search:
        members_query = members_query.filter(
            Q(name__icontains=search) | Q(email__icontains=search) | Q(phone__icontains=search)
            | Q(home_phone__icontains=search) | Q(work_phone__icontains=search)
        )
    if selected_status:
        members_query = members_query.filter(status=selected_status)
    if selected_ministry.isdigit():
        members_query = members_query.filter(ministries__id=selected_ministry)

    def query_for(**overrides):
        params = {'q': search, 'status': selected_status, 'ministry': selected_ministry}
        params.update(overrides)
        return urlencode({key: value for key, value in params.items() if value})

    status_counts = dict(Member.objects.values_list('status').annotate(total=Count('id')))
    tabs = [{'value': '', 'label': 'Todos', 'count': sum(status_counts.values()), 'query': query_for(status='')}]
    for value, _label in Member.Status.choices:
        tabs.append({'value': value, 'label': MEMBER_TAB_LABELS[value], 'count': status_counts.get(value, 0), 'query': query_for(status=value)})

    page = Paginator(members_query, 12).get_page(request.GET.get('page'))
    for member in page:
        member.whatsapp_url = _member_whatsapp(member)

    context.update({
        'members': page,
        'filtered_count': members_query.count(),
        'search': search,
        'selected_status': selected_status,
        'selected_ministry': selected_ministry,
        'status_choices': Member.Status.choices,
        'ministries': Ministry.objects.all(),
        'tabs': tabs,
        'page_query': query_for(),
        'baptized_count': Member.objects.filter(Q(baptism_date__isnull=False) | Q(baptized=True)).count(),
    })
    return render(request, 'core/members.html', context)


@staff_required
def member_detail(request, pk):
    member = get_object_or_404(Member.objects.prefetch_related('ministries').select_related('user'), pk=pk)
    return render(request, 'core/member_detail.html', {
        'member': member,
        'whatsapp_url': _member_whatsapp(member),
        'age': _age_on(member.birth_date) if member.birth_date else None,
    })


@staff_required
@transaction.atomic
def member_form(request, pk=None):
    instance = get_object_or_404(Member, pk=pk) if pk else None
    form = MemberForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except CloudinaryError:
            logger.warning('Member photo upload failed.', exc_info=True)
            form.add_error('photo', 'Não foi possível enviar a foto. Verifique a configuração do armazenamento e tente novamente.')
        else:
            messages.success(request, 'Membro salvo com sucesso.')
            return redirect('members')
    if request.method == 'POST' and form.errors:
        logger.info('Member form rejected: %s', form.errors.as_json())
    return render(request, 'core/member_form.html', {
        'form': form,
        'title': 'Editar membro' if instance else 'Novo membro',
        'member': instance,
    })


MINISTRY_TAB_LABELS = {
    Ministry.Status.ACTIVE: 'Ativos',
    Ministry.Status.RECRUITING: 'Precisam de voluntários',
}


@staff_required
def ministries(request):
    search = request.GET.get('q', '').strip()
    selected_status = request.GET.get('status', '').strip()
    ministries_query = Ministry.objects.annotate(member_count=Count('members'))
    if search:
        ministries_query = ministries_query.filter(
            Q(name__icontains=search) | Q(leader_name__icontains=search)
        )
    if selected_status:
        ministries_query = ministries_query.filter(status=selected_status)

    def query_for(**overrides):
        params = {'q': search, 'status': selected_status}
        params.update(overrides)
        return urlencode({key: value for key, value in params.items() if value})

    status_counts = dict(Ministry.objects.values_list('status').annotate(total=Count('id')))
    tabs = [{'value': '', 'label': 'Todos', 'count': sum(status_counts.values()), 'query': query_for(status='')}]
    for value, _label in Ministry.Status.choices:
        tabs.append({'value': value, 'label': MINISTRY_TAB_LABELS[value], 'count': status_counts.get(value, 0), 'query': query_for(status=value)})
    return render(request, 'core/ministries.html', {
        'ministries': ministries_query,
        'filtered_count': ministries_query.count(),
        'tabs': tabs,
        'search': search,
        'selected_status': selected_status,
    })


@staff_required
def ministry_detail(request, pk):
    ministry = get_object_or_404(Ministry, pk=pk)
    people = list(ministry.members.select_related('user').order_by('name'))
    for person in people:
        person.whatsapp_url = _member_whatsapp(person)
    total = len(people)
    counts = {}
    for person in people:
        counts[person.status] = counts.get(person.status, 0) + 1
    breakdown = [
        {'label': MEMBER_TAB_LABELS[value], 'count': counts[value], 'percent': round(100 * counts[value] / total)}
        for value, _label in Member.Status.choices if counts.get(value)
    ]
    return render(request, 'core/ministry_detail.html', {
        'ministry': ministry,
        'people': people,
        'total': total,
        'active_total': counts.get(Member.Status.ACTIVE, 0) + counts.get(Member.Status.LEADERSHIP, 0),
        'newcomers_total': counts.get(Member.Status.NEW, 0) + counts.get(Member.Status.VISITOR, 0),
        'breakdown': breakdown,
        'available_members': Member.objects.exclude(ministries=ministry).order_by('name'),
    })


@staff_required
@require_POST
def ministry_member_add(request, pk):
    ministry = get_object_or_404(Ministry, pk=pk)
    member_id = request.POST.get('member_id', '')
    member = Member.objects.filter(pk=member_id).first() if member_id.isdigit() else None
    if member is None:
        messages.error(request, 'Escolha uma pessoa da lista para adicionar.')
    else:
        ministry.members.add(member)
        messages.success(request, f'{member.name} agora faz parte de {ministry.name}.')
    return redirect('ministry_detail', pk=ministry.pk)


@staff_required
@require_POST
def ministry_member_remove(request, pk, member_pk):
    ministry = get_object_or_404(Ministry, pk=pk)
    member = get_object_or_404(Member, pk=member_pk)
    ministry.members.remove(member)
    messages.success(request, f'{member.name} saiu de {ministry.name}.')
    return redirect('ministry_detail', pk=ministry.pk)


@staff_required
def books(request):
    books_query = Book.objects.all()
    search = request.GET.get('q', '').strip()
    if search:
        books_query = books_query.filter(Q(title__icontains=search) | Q(subtitle__icontains=search) | Q(author_name__icontains=search))
    return render(request, 'core/books.html', {
        'books': books_query,
        'filtered_count': books_query.count(),
        'featured_count': Book.objects.filter(is_featured=True).count(),
        'available_count': Book.objects.filter(is_available=True).count(),
        'search': search,
    })


@staff_required
def book_form(request, pk=None):
    instance = get_object_or_404(Book, pk=pk) if pk else None
    form = BookForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        book = form.save()
        messages.success(request, 'Livro salvo com sucesso.')
        return redirect('books')
    return render(request, 'core/book_form.html', {
        'form': form,
        'title': 'Editar livro' if instance else 'Novo livro',
        'cancel_url': reverse('books'),
    })


@staff_required
def book_delete(request, pk):
    book = get_object_or_404(Book, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    book.delete()
    messages.success(request, 'Livro excluído com sucesso.')
    return redirect('books')


@staff_required
def ministry_form(request, pk=None):
    instance = get_object_or_404(Ministry, pk=pk) if pk else None
    form = MinistryForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Ministério salvo com sucesso.')
        return redirect('ministries')
    return render(request, 'core/ministry_form.html', {
        'form': form,
        'ministry': instance,
        'participants': instance.members.count() if instance else 0,
        'title': 'Editar ministério' if instance else 'Novo ministério',
    })


@pastor_required
def membership_applications(request):
    search = request.GET.get('q', '').strip()
    applications = MembershipApplication.objects.select_related('created_by')
    if search:
        applications = applications.filter(
            Q(candidate_name__icontains=search) | Q(candidate_email__icontains=search)
        )
    return render(request, 'core/membership_applications.html', {
        'applications': applications,
        'search': search,
    })


@pastor_required
def membership_application_form(request, pk=None):
    instance = get_object_or_404(MembershipApplication, pk=pk) if pk else None
    form = MembershipApplicationForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        form.save(request.user)
        messages.success(request, 'Questionário de membresia salvo com segurança.')
        return redirect('membership_applications')
    return render(request, 'core/membership_application_form.html', {
        'form': form,
        'application': instance,
        'candidate_link': request.build_absolute_uri(
            reverse('membership_candidate_form', args=[instance.access_token])
        ) if instance else '',
    })


@pastor_required
def membership_application_link_action(request, pk, action):
    application = get_object_or_404(MembershipApplication, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para alterar o link.')
    if action == 'renew':
        import uuid
        application.access_token = uuid.uuid4()
        application.link_expires_at = timezone.now() + timedelta(days=14)
        application.link_revoked_at = None
        application.submitted_at = None
        application.consented_at = None
        application.status = MembershipApplication.Status.DRAFT
        application.save(update_fields=[
            'access_token', 'link_expires_at', 'link_revoked_at', 'submitted_at',
            'consented_at', 'status', 'updated_at',
        ])
        messages.success(request, 'Novo link gerado com validade de 14 dias.')
    elif action == 'revoke':
        application.link_revoked_at = timezone.now()
        application.save(update_fields=['link_revoked_at', 'updated_at'])
        messages.success(request, 'Link de preenchimento revogado.')
    else:
        return HttpResponseForbidden('Ação inválida.')
    return redirect('membership_application_edit', pk=application.pk)


@transaction.atomic
def membership_candidate_form(request, token):
    applications = MembershipApplication.objects.select_for_update() if request.method == 'POST' else MembershipApplication.objects
    application = get_object_or_404(applications, access_token=token)
    if application.submitted_at:
        response = render(request, 'core/membership_candidate_unavailable.html', {
            'title': 'Questionário já enviado',
            'message': 'Suas respostas já foram recebidas. Entre em contato com a igreja se precisar de ajuda.',
        })
        response['Cache-Control'] = 'no-store'
        return response
    if application.link_revoked_at or application.link_expires_at <= timezone.now():
        response = render(request, 'core/membership_candidate_unavailable.html', {
            'title': 'Link indisponível',
            'message': 'Este link expirou ou foi revogado. Solicite um novo link ao responsável pastoral.',
        }, status=410)
        response['Cache-Control'] = 'no-store'
        return response
    form = MembershipCandidateForm(request.POST or None, instance=application)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('membership_candidate_thanks')
    response = render(request, 'core/membership_candidate_form.html', {
        'form': form,
        'application': application,
    })
    response['Cache-Control'] = 'no-store'
    return response


def membership_candidate_thanks(request):
    return render(request, 'core/membership_candidate_thanks.html')


@staff_required
def ministry_delete(request, pk):
    ministry = get_object_or_404(Ministry, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    ministry.delete()
    messages.success(request, 'Ministério excluído com sucesso.')
    return redirect('ministries')


@staff_required
def courses(request):
    courses_query = Course.objects.prefetch_related('lessons').annotate(lesson_count=Count('lessons'))
    search = request.GET.get('q', '').strip()
    if search:
        courses_query = courses_query.filter(Q(title__icontains=search) | Q(instructor__icontains=search))
    return render(request, 'core/courses.html', {
        'courses': courses_query,
        'search': search,
        'course_count': Course.objects.count(),
        'published_count': Course.objects.filter(published=True).count(),
        'lesson_count': Lesson.objects.count(),
    })


@staff_required
def course_form(request, pk=None):
    instance = get_object_or_404(Course, pk=pk) if pk else None
    form = CourseForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        course = form.save()
        messages.success(request, 'Curso salvo com sucesso.')
        return redirect('course_manage', pk=course.pk)
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar curso' if instance else 'Novo curso',
        'back_url': 'courses',
    })


@staff_required
def course_manage(request, pk):
    course = get_object_or_404(Course.objects.prefetch_related('lessons'), pk=pk)
    return render(request, 'core/course_manage.html', {'course': course})


@staff_required
def course_delete(request, pk):
    course = get_object_or_404(Course, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    course.delete()
    messages.success(request, 'Curso excluído com sucesso.')
    return redirect('courses')


@staff_required
def lesson_form(request, course_pk, pk=None):
    course = get_object_or_404(Course, pk=course_pk)
    instance = get_object_or_404(Lesson, pk=pk, course=course) if pk else None
    form = LessonForm(request.POST or None, instance=instance, course=course)
    if request.method == 'POST' and form.is_valid():
        lesson = form.save(commit=False)
        lesson.course = course
        lesson.save()
        messages.success(request, 'Aula salva com sucesso.')
        return redirect('course_manage', pk=course.pk)
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar aula' if instance else f'Nova aula: {course.title}',
        'back_url': 'course_manage',
        'back_url_arg': course.pk,
    })


@staff_required
def lesson_delete(request, course_pk, pk):
    lesson = get_object_or_404(Lesson, pk=pk, course_id=course_pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    lesson.delete()
    messages.success(request, 'Aula excluída com sucesso.')
    return redirect('course_manage', pk=course_pk)


@login_required
def member_courses(request):
    courses_query = Course.objects.filter(published=True).prefetch_related('lessons')
    completed_lesson_ids = set(request.user.lesson_progress.values_list('lesson_id', flat=True))
    evaluations = {item.course_id: item for item in request.user.course_evaluations.all()}
    for course in courses_query:
        lesson_ids = [lesson.pk for lesson in course.lessons.all()]
        completed_count = len(completed_lesson_ids.intersection(lesson_ids))
        course.progress_percent = round(completed_count * 100 / len(lesson_ids)) if lesson_ids else 0
        course.evaluation = evaluations.get(course.pk)
    return render(request, 'core/member_courses.html', {'courses': courses_query})


@login_required
def member_course_detail(request, pk, lesson_pk=None):
    course = get_object_or_404(Course.objects.prefetch_related('lessons'), pk=pk, published=True)
    lessons = list(course.lessons.all())
    selected_lesson = get_object_or_404(course.lessons, pk=lesson_pk) if lesson_pk else (lessons[0] if lessons else None)
    completed_lesson_ids = set(request.user.lesson_progress.filter(
        lesson__course=course,
    ).values_list('lesson_id', flat=True))
    completed_count = len(completed_lesson_ids)
    progress_percent = round(completed_count * 100 / len(lessons)) if lessons else 0
    evaluation = CourseEvaluation.objects.filter(user=request.user, course=course).first()
    return render(request, 'core/member_course_detail.html', {
        'course': course,
        'lessons': lessons,
        'selected_lesson': selected_lesson,
        'completed_lesson_ids': completed_lesson_ids,
        'completed_count': completed_count,
        'progress_percent': progress_percent,
        'evaluation': evaluation,
    })


@login_required
def lesson_complete(request, course_pk, pk):
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para concluir uma aula.')
    lesson = get_object_or_404(Lesson, pk=pk, course_id=course_pk, course__published=True)
    LessonProgress.objects.get_or_create(user=request.user, lesson=lesson)
    messages.success(request, 'Aula marcada como concluída.')
    return redirect('member_course_lesson', pk=course_pk, lesson_pk=pk)


@login_required
@transaction.atomic
def course_evaluation(request, pk):
    course = get_object_or_404(Course, pk=pk, published=True)
    existing = CourseEvaluation.objects.filter(user=request.user, course=course).first()
    if existing:
        return redirect('course_certificate', certificate_id=existing.certificate_id)
    lesson_count = course.lessons.count()
    completed_count = request.user.lesson_progress.filter(lesson__course=course).count()
    if not lesson_count or completed_count != lesson_count:
        messages.error(request, 'Conclua todas as aulas antes de realizar a avaliação.')
        return redirect('member_course_detail', pk=course.pk)
    form = CourseEvaluationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        evaluation = form.save(commit=False)
        evaluation.user = request.user
        evaluation.course = course
        evaluation.save()
        messages.success(request, 'Avaliação enviada. Seu certificado está pronto!')
        return redirect('course_certificate', certificate_id=evaluation.certificate_id)
    return render(request, 'core/course_evaluation.html', {'course': course, 'form': form})


@login_required
def course_certificate(request, certificate_id):
    from django.contrib.staticfiles import finders
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    evaluation = get_object_or_404(
        CourseEvaluation.objects.select_related('course', 'user'),
        certificate_id=certificate_id,
        user=request.user,
    )
    member = Member.objects.filter(user=request.user).first()
    student_name = member.name if member else (request.user.get_full_name() or request.user.username)
    template_path = finders.find('certificado.pdf')
    template = PdfReader(template_path)
    page = template.pages[0]
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    overlay = BytesIO()
    pdf = canvas.Canvas(overlay, pagesize=(width, height), pageCompression=1)
    pdf.setTitle(f'Certificado - {evaluation.course.title}')
    pdf.setAuthor('Igreja Batista Regular Canaã')

    def draw_fitted(text, y, max_size, max_width, font='Helvetica-Bold', min_size=10):
        size = max_size
        while size > min_size and stringWidth(text, font, size) > max_width:
            size -= 1
        pdf.setFont(font, size)
        pdf.drawCentredString(width / 2, y, text)

    navy = HexColor('#071f49')
    gold = HexColor('#b4873b')
    pdf.setFillColor(navy)
    draw_fitted('CERTIFICADO DE CONCLUSÃO', 418, 30, width - 300)
    pdf.setFont('Helvetica', 14)
    pdf.drawCentredString(width / 2, 370, 'Certificamos que')
    pdf.setFillColor(gold)
    draw_fitted(student_name, 326, 27, width - 190, min_size=16)
    pdf.setStrokeColor(gold)
    pdf.setLineWidth(1)
    pdf.line(150, 314, width - 150, 314)
    pdf.setFillColor(navy)
    pdf.setFont('Helvetica', 14)
    pdf.drawCentredString(width / 2, 280, 'concluiu integralmente o curso')
    draw_fitted(evaluation.course.title, 242, 22, width - 190, min_size=13)
    instructor = f', ministrado por {evaluation.course.instructor}' if evaluation.course.instructor else ''
    completion_text = f'em {timezone.localtime(evaluation.completed_at):%d/%m/%Y}{instructor}.'
    draw_fitted(completion_text, 205, 12, width - 220, font='Helvetica', min_size=9)
    pdf.setStrokeColor(gold)
    pdf.line(width / 2 - 120, 128, width / 2 + 120, 128)
    pdf.setFillColor(navy)
    pdf.setFont('Helvetica-Bold', 11)
    pdf.drawCentredString(width / 2, 111, 'Igreja Batista Regular Canaã')
    pdf.setFillColor(HexColor('#68758d'))
    pdf.setFont('Helvetica', 8)
    pdf.drawCentredString(width / 2, 73, f'Código de autenticidade: {evaluation.certificate_id}')
    pdf.showPage()
    pdf.save()

    overlay.seek(0)
    page.merge_page(PdfReader(overlay).pages[0])
    output = BytesIO()
    writer = PdfWriter()
    writer.add_page(page)
    writer.add_metadata({
        '/Title': f'Certificado - {evaluation.course.title}',
        '/Author': 'Igreja Batista Regular Canaã',
    })
    writer.write(output)
    response = HttpResponse(output.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="certificado-curso-{evaluation.course_id}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response


@staff_required
def events(request):
    stored_kinds = Event.objects.order_by('kind').values_list('kind', flat=True).distinct()
    return render(request, 'core/events.html', {
        'event_kinds': list(dict.fromkeys([*Event.Classification.values, *stored_kinds])),
        **dashboard_context(request.user),
    })


@staff_required
def event_feed(request):
    from swingtime.models import Occurrence

    try:
        range_start = timezone.datetime.fromisoformat(request.GET['start'])
        range_end = timezone.datetime.fromisoformat(request.GET['end'])
    except (KeyError, ValueError):
        return JsonResponse({'error': 'Período inválido.'}, status=400)

    kind = request.GET.get('kind', '').strip()
    occurrences = Occurrence.objects.select_related('event', 'event__church_event').filter(
        start_time__lt=range_end,
        end_time__gt=range_start,
        event__church_event__isnull=False,
    )
    if kind:
        occurrences = occurrences.filter(event__church_event__kind=kind)

    payload = []
    for occurrence in occurrences:
        church_event = occurrence.event.church_event
        payload.append({
            'id': str(occurrence.pk),
            'title': occurrence.event.title,
            'start': occurrence.start_time.isoformat(),
            'end': occurrence.end_time.isoformat(),
            'backgroundColor': EVENT_COLORS.get(church_event.kind, DEFAULT_EVENT_COLOR),
            'borderColor': EVENT_COLORS.get(church_event.kind, DEFAULT_EVENT_COLOR),
            'extendedProps': {
                'churchEventId': church_event.pk,
                'kind': church_event.kind,
                'location': church_event.location,
                'description': church_event.description or 'Programação da comunidade.',
                'expectedAttendance': church_event.expected_attendance,
            },
        })
    return JsonResponse(payload, safe=False)


@staff_required
def event_form(request, pk=None):
    instance = get_object_or_404(Event, pk=pk) if pk else None
    form = EventForm(request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        event = form.save()
        sync_calendar_event(event)
        messages.success(request, 'Evento salvo com sucesso.')
        return redirect('events')
    return render(request, 'core/event_form.html', {
        'form': form,
        'title': 'Editar evento' if instance else 'Novo evento',
        'cancel_url': reverse('events'),
    })


@staff_required
def event_delete(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    calendar_event = event.calendar_event
    event.delete()
    if calendar_event:
        calendar_event.delete()
    messages.success(request, 'Evento excluído com sucesso.')
    return redirect('events')


def sync_calendar_event(event):
    from swingtime.models import Event as CalendarEvent, EventType, Occurrence

    event.refresh_from_db()
    event_type = EventType.objects.filter(label=event.kind[:50]).first()
    if event_type is None:
        base = ''.join(character for character in event.kind.lower() if character.isalnum())[:4] or 'evt'
        abbreviation = base
        counter = 1
        while EventType.objects.filter(abbr=abbreviation).exists():
            suffix = str(counter)
            abbreviation = f'{base[:4 - len(suffix)]}{suffix}'
            counter += 1
        event_type = EventType.objects.create(abbr=abbreviation, label=event.kind[:50])
    calendar_event = event.calendar_event or CalendarEvent()
    calendar_event.title = event.title
    calendar_event.description = event.description
    calendar_event.event_type = event_type
    calendar_event.save()
    calendar_event.occurrence_set.all().delete()
    Occurrence.objects.create(
        event=calendar_event,
        start_time=event.starts_at,
        end_time=event.starts_at + timedelta(hours=2),
    )
    if event.calendar_event_id != calendar_event.pk:
        event.calendar_event = calendar_event
        event.save(update_fields=['calendar_event'])


@staff_required
def reports(request):
    context = dashboard_context(request.user)
    context['ministries'] = Ministry.objects.annotate(member_count=Count('members'))
    context['contacts_pending'] = ContactLead.objects.filter(contacted=False).count()
    context['reports_chart'] = reports_chart(Member.objects.all())
    return render(request, 'core/reports.html', context)


@user_manager_required
def user_accounts(request):
    search = request.GET.get('q', '').strip()
    selected_role = request.GET.get('role', '').strip()
    users = User.objects.select_related('access_profile', 'member_profile').order_by('first_name', 'username')
    if search:
        users = users.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(username__icontains=search)
            | Q(email__icontains=search)
        )
    if selected_role:
        users = users.filter(access_profile__role=selected_role)
    context = {
        'users': Paginator(users, 15).get_page(request.GET.get('page')),
        'filtered_count': users.count(),
        'search': search,
        'selected_role': selected_role,
        'role_choices': AccessProfile.Role.choices,
        'active_users': User.objects.filter(is_active=True).count(),
        'admin_users': AccessProfile.objects.filter(role__in=AccessProfile.ADMIN_ROLES).count(),
    }
    return render(request, 'core/user_accounts.html', context)


@user_manager_required
@transaction.atomic
def user_account_form(request, pk=None):
    instance = get_object_or_404(User, pk=pk) if pk else None
    form = UserAccountForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        if instance == request.user and not form.cleaned_data['is_active']:
            form.add_error('is_active', 'Você não pode desativar sua própria conta.')
        elif instance == request.user and form.cleaned_data['role'] not in AccessProfile.USER_MANAGER_ROLES:
            form.add_error('role', 'Você não pode remover sua própria permissão de gestão.')
        else:
            try:
                with transaction.atomic():
                    form.save()
            except CloudinaryError:
                form.add_error('photo', 'Não foi possível enviar a foto. Verifique a configuração do armazenamento e tente novamente.')
            else:
                messages.success(request, 'Usuário salvo com sucesso.')
                return redirect('user_accounts')
    return render(request, 'core/entity_form.html', {
        'form': form,
        'title': 'Editar usuário' if instance else 'Novo usuário',
        'back_url': 'user_accounts',
    })


@user_manager_required
@transaction.atomic
def user_account_delete(request, pk):
    user = get_object_or_404(User, pk=pk)
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para excluir.')
    if user == request.user:
        messages.error(request, 'Você não pode excluir sua própria conta.')
    elif user.is_superuser:
        messages.error(request, 'Uma conta de superusuário não pode ser excluída por esta tela.')
    else:
        user.delete()
        messages.success(request, 'Usuário excluído com sucesso.')
    return redirect('user_accounts')


@login_required
@require_http_methods(['GET', 'HEAD'])
def member_portal(request):
    try:
        member = request.user.member_profile
    except Member.DoesNotExist:
        if is_panel_user(request.user):
            return redirect('dashboard')
        return HttpResponseForbidden('Este usuário não possui perfil de membro.')

    today = timezone.localdate()
    hour = timezone.localtime().hour
    greeting = 'Bom dia' if hour < 12 else 'Boa tarde' if hour < 18 else 'Boa noite'
    done_days = set(request.user.bible_reading_progress.values_list('day', flat=True))
    plan = ReadingPlanSettings.load()
    church_day = plan.church_day(today)
    plan_day = church_day or min(next_open_day(done_days), PLAN_DAYS)
    plan_standing = standing(done_days, church_day)
    own_birthday = member.birth_date and (member.birth_date.month, member.birth_date.day) == (today.month, today.day)

    # Só as contribuições do próprio membro (já registradas pela Tesouraria), nunca as de outros.
    contributions = Movement.objects.live().filter(member=member, kind=Kind.INCOME).select_related('category')
    contribution_total = contributions.filter(status=Status.CONFIRMED).aggregate(total=Sum('amount'))['total'] or Decimal('0')

    return render(request, 'core/member_portal.html', {
        'member': member,
        'first_name': member.name.split()[0],
        'greeting': greeting,
        'today': today,
        'own_birthday': own_birthday,
        'pastor_word': PastorWord.current(today),
        'week': week_program(today),
        'birthdays': birthdays(today),
        'plan_day': plan_day,
        'plan_readings': day_readings(plan_day),
        'plan_done_count': len(done_days),
        'plan_percent': round(len(done_days) * 100 / PLAN_DAYS),
        'plan_finished': len(done_days) >= PLAN_DAYS,
        'plan_church_day': church_day,
        'plan_readers': readers_count(plan_day),
        'plan_today_done': plan_day in done_days,
        'plan_behind': plan_standing['behind_count'],
        'plan_first_behind': plan_standing['first_behind'],
        'plan_start_future': plan.start_date if plan.start_date and plan.start_date > today else None,
        'contributions': contributions[:5],
        'contribution_total': contribution_total,
    })


@login_required
def bible_reader(request):
    book = get_book(request.GET.get('livro', 'joao')) or get_book('joao')
    try:
        chapter_number = int(request.GET.get('capitulo', 3))
    except (TypeError, ValueError):
        chapter_number = 1
    chapter_number = min(max(chapter_number, 1), book[2])
    chapter = get_chapter(book[0], chapter_number)
    reference = f'{book[1]} {chapter_number}'
    note = BibleNote.objects.filter(user=request.user, reference=reference).first()
    return render(request, 'core/bible_reader.html', {
        'books': BIBLE_BOOKS,
        'selected_book': book,
        'chapter_number': chapter_number,
        'chapter_numbers': range(1, book[2] + 1),
        'chapter': chapter,
        'translation': TRANSLATION,
        'previous_chapter': chapter_number - 1 if chapter_number > 1 else None,
        'next_chapter': chapter_number + 1 if chapter_number < book[2] else None,
        'note_form': BibleNoteForm(instance=note),
        'recent_notes': request.user.bible_notes.all()[:4],
        'recent_favorites': request.user.bible_favorites.all()[:5],
    })


@login_required
@transaction.atomic
def bible_note_save(request):
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para salvar.')
    book = get_book(request.POST.get('book', ''))
    try:
        chapter_number = int(request.POST.get('chapter', 0))
    except (TypeError, ValueError):
        chapter_number = 0
    if not book or not 1 <= chapter_number <= book[2]:
        return HttpResponseForbidden('Referência inválida.')
    reference = f'{book[1]} {chapter_number}'
    note = BibleNote.objects.filter(user=request.user, reference=reference).first()
    form = BibleNoteForm(request.POST, instance=note)
    if form.is_valid():
        saved_note = form.save(commit=False)
        saved_note.user = request.user
        saved_note.reference = reference
        saved_note.save()
        messages.success(request, 'Anotação salva na sua jornada.')
    else:
        messages.error(request, 'Não foi possível salvar a anotação.')
    try:
        plan_day = int(request.POST.get('day', 0))
    except (TypeError, ValueError):
        plan_day = 0
    if 1 <= plan_day <= PLAN_DAYS:
        return redirect(f"{reverse('bible_plan')}?dia={plan_day}#nota-{book[0]}-{chapter_number}")
    return redirect(f"{reverse('bible_reader')}?livro={book[0]}&capitulo={chapter_number}#anotacao")


@login_required
@transaction.atomic
def bible_favorite_toggle(request):
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para favoritar.')
    book = get_book(request.POST.get('book', ''))
    try:
        chapter_number = int(request.POST.get('chapter', 0))
        verse_number = int(request.POST.get('verse', 0))
    except (TypeError, ValueError):
        return HttpResponseForbidden('Referência inválida.')
    if not book or not 1 <= chapter_number <= book[2] or verse_number < 1:
        return HttpResponseForbidden('Referência inválida.')
    chapter = get_chapter(book[0], chapter_number)
    verse = next((item for item in (chapter or {}).get('verses', []) if item['verse'] == verse_number), None)
    if not verse:
        return HttpResponseForbidden('Versículo não encontrado.')
    reference = f'{book[1]} {chapter_number}:{verse_number}'
    favorite, created = BibleFavorite.objects.get_or_create(
        user=request.user,
        reference=reference,
        defaults={'text': verse['text'].strip()},
    )
    if not created:
        favorite.delete()
    return redirect(f"{reverse('bible_reader')}?livro={book[0]}&capitulo={chapter_number}#v{verse_number}")

@login_required
def bible_search(request):
    query = request.GET.get('q', '').strip()[:100]
    parsed = parse_reference(query)
    if parsed:
        book, chapter_number, verse, _end = parsed
        anchor = f'#v{verse}' if verse else ''
        return redirect(f"{reverse('bible_reader')}?livro={book[0]}&capitulo={chapter_number}{anchor}")
    return render(request, 'core/bible_search.html', {
        'query': query,
        'results': search_text(query) if query else [],
        'translation': TRANSLATION,
    })


def _plan_day_from_request(request, default):
    try:
        day = int(request.GET.get('dia', default))
    except (TypeError, ValueError):
        return default
    return min(max(day, 1), PLAN_DAYS)


@login_required
def bible_plan(request):
    today = timezone.localdate()
    plan = ReadingPlanSettings.load()
    church_day = plan.church_day(today)
    done = set(request.user.bible_reading_progress.values_list('day', flat=True))
    next_day = next_open_day(done)
    day = _plan_day_from_request(request, church_day or min(next_day, PLAN_DAYS))
    readings = day_readings(day)
    book_names = {slug: name for slug, name, _count in BIBLE_BOOKS}
    notes = {
        note.reference: note.content
        for note in BibleNote.objects.filter(
            user=request.user,
            reference__in=[f"{book_names[item['book']]} {number}" for item in readings
                           for number in range(item['start'], item['end'] + 1)],
        )
    }
    for item in readings:
        item['chapters'] = get_passage(item['book'], item['start'], item['end'])
        for chapter in item['chapters']:
            chapter['note'] = notes.get(f"{item['name']} {chapter['number']}", '')
    upcoming = [
        {'day': number, 'readings': day_readings(number), 'done': number in done}
        for number in range(day + 1, min(day + 7, PLAN_DAYS) + 1)
    ]
    return render(request, 'core/bible_plan.html', {
        'day': day,
        'readings': readings,
        'translation': TRANSLATION,
        'is_done': day in done,
        'previous_day': day - 1 if day > 1 else None,
        'next_day_link': day + 1 if day < PLAN_DAYS else None,
        'upcoming': upcoming,
        'done_count': len(done),
        'plan_days': PLAN_DAYS,
        'percent': round(len(done) * 100 / PLAN_DAYS),
        'finished': next_day > PLAN_DAYS,
        'church_day': church_day,
        'is_church_day': church_day == day,
        'church_plan_start': plan.start_date if plan.start_date and plan.start_date > today else None,
        'readers': readers_count(day),
        **standing(done, church_day),
    })


@login_required
@transaction.atomic
def bible_plan_toggle(request):
    if request.method != 'POST':
        return HttpResponseForbidden('Use POST para marcar a leitura.')
    try:
        day = int(request.POST.get('day', 0))
    except (TypeError, ValueError):
        day = 0
    if not 1 <= day <= PLAN_DAYS:
        return HttpResponseForbidden('Dia inválido.')
    progress, created = BibleReadingProgress.objects.get_or_create(user=request.user, day=day)
    if not created:
        progress.delete()
    return redirect(f"{reverse('bible_plan')}?dia={day}")

# Create your views here.
