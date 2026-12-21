import anthropic
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import FormView, TemplateView

from advanced_report_builder.ai import verify
from report_builder_examples import assistant
from report_builder_examples.models import AssistantChat, AssistantSettings
from report_builder_examples.views.base import MainMenu

LOGIN_URL = reverse_lazy('admin:login')


class SignedIn(LoginRequiredMixin):
    login_url = LOGIN_URL


class AssistantView(SignedIn, MainMenu, TemplateView):
    """The chat page: the person's chats down the side, the open one in the middle."""

    template_name = 'report_builder_examples/assistant.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        chats = AssistantChat.objects.filter(user=self.request.user).order_by('-modified')
        chat_id = self.request.GET.get('chat', '')
        context['chats'] = chats[:50]
        context['chat'] = chats.filter(pk=chat_id).first() if chat_id.isdigit() else None
        config = AssistantSettings.load()
        context['has_key'] = assistant.has_key(config)
        context['model'] = config.get_model_display()
        return context


def _chat(request, chat_id):
    if not request.user.is_authenticated:
        raise Http404
    # A chat whose thread died with a restart is let go here, so it can carry on.
    return assistant.recover(get_object_or_404(AssistantChat, pk=chat_id, user=request.user))


def _state(chat):
    return {
        'chat_id': chat.pk,
        'title': chat.title,
        'running': chat.running,
        'transcript': chat.transcript,
        'undone': [run['number'] for run in chat.runs if run['undone']],
    }


class AssistantSend(SignedIn, View):
    """A message from the person: answered on a thread of its own, which the page polls."""

    def post(self, request):
        text = request.POST.get('text', '').strip()
        if not text:
            return JsonResponse({'error': 'Type a message first.'}, status=400)
        if not assistant.has_key(AssistantSettings.load()):
            return JsonResponse({'error': 'Add an API key on the AI settings page first.'}, status=400)
        chat_id = request.POST.get('chat_id')
        chat = _chat(request, chat_id) if chat_id else AssistantChat.objects.create(user=request.user)
        # Claimed in one update, so two sends at once can't both start a turn.
        if not AssistantChat.objects.filter(pk=chat.pk, running=False).update(running=True):
            return JsonResponse({'error': 'Wait for the answer to the last message.'}, status=409)
        chat.refresh_from_db()
        chat.transcript.append({'role': 'user', 'text': text})
        chat.save(update_fields=['transcript', 'modified'])
        assistant.run_in_background(chat, text, request.get_host(), verify.client_meta(request))
        return JsonResponse(_state(chat))


class AssistantPoll(SignedIn, View):
    def get(self, request, chat_id):
        return JsonResponse(_state(_chat(request, chat_id)))


class AssistantUndo(SignedIn, View):
    def post(self, request, chat_id, number):
        _chat(request, chat_id)
        with transaction.atomic():
            # Locked, so a message sent meanwhile (another tab) waits rather than being written over.
            chat = AssistantChat.objects.select_for_update().get(pk=chat_id)
            if chat.running:
                return JsonResponse({'error': 'Wait for the answer to the last message.'}, status=409)
            problem = assistant.undo_run(chat, number)
        state = _state(chat)
        if problem:
            state['error'] = problem
        return JsonResponse(state)


class AssistantDelete(SignedIn, View):
    def post(self, request, chat_id):
        chat = _chat(request, chat_id)
        if chat.running:
            # Its thread would lose the record of a plan it builds, and with it the Undo.
            messages.warning(request, 'Wait for the answer before deleting the chat.')
            return redirect(f'{reverse("report_builder_examples:assistant")}?chat={chat.pk}')
        chat.delete()
        return redirect('report_builder_examples:assistant')


# --- Settings ----------------------------------------------------------------------------------------
class AssistantSettingsForm(forms.ModelForm):
    api_key = forms.CharField(
        label='API key',
        required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'off'}),
        help_text='Leave empty to keep the key you have.',
    )
    clear_key = forms.BooleanField(label='Remove the saved key', required=False)

    class Meta:
        model = AssistantSettings
        fields = ('api_key', 'model', 'effort')
        help_texts = {
            'effort': 'How hard the model works at each step. Higher is more thorough, slower and costs more.',
        }

    def clean(self):
        cleaned = super().clean()
        key = cleaned.get('api_key', '').strip()
        if cleaned.get('clear_key'):
            cleaned['api_key'] = ''
        elif not key:
            cleaned['api_key'] = self.instance.api_key
        else:
            cleaned['api_key'] = key
        config = AssistantSettings(api_key=cleaned['api_key'], model=cleaned.get('model'))
        if (key or cleaned.get('model') != self.initial.get('model')) and assistant.has_key(config):
            self._check(config)
        return cleaned

    def _check(self, config):
        """Ask the API for the model with the key: a free call that fails on a bad key or an unknown model."""
        try:
            assistant.client(config).models.retrieve(config.model)
        except anthropic.AuthenticationError:
            raise forms.ValidationError('The API refused that key.') from None
        except anthropic.NotFoundError:
            raise forms.ValidationError(f'This key cannot use {config.get_model_display()}.') from None
        except anthropic.APIError as error:
            self.warning = f'The key could not be checked ({error.__class__.__name__}); it is saved anyway.'

    def save(self, commit=True):
        self.instance.api_key = self.cleaned_data['api_key']
        return super().save(commit)


class AssistantSettingsView(SignedIn, UserPassesTestMixin, MainMenu, FormView):
    """The API key, kept in the database rather than in a file git could pick up, and the model."""

    template_name = 'report_builder_examples/assistant_settings.html'
    form_class = AssistantSettingsForm

    def test_func(self):
        return self.request.user.is_staff

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            raise Http404
        return redirect_to_login(self.request.get_full_path(), LOGIN_URL)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), 'instance': AssistantSettings.load()}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        config = AssistantSettings.load()
        context['saved_key'] = f'…{config.api_key[-4:]}' if config.api_key else None
        context['env_key'] = assistant.has_key(AssistantSettings())
        return context

    def form_valid(self, form):
        form.save()
        warning = getattr(form, 'warning', None)
        if warning:
            messages.warning(self.request, warning)
        else:
            messages.success(self.request, 'Saved.')
        return redirect(reverse('report_builder_examples:assistant_settings'))
