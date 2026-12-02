import base64
import hashlib
import http.server
import json
import os
import queue
import secrets
import re
import subprocess
import time
import tempfile
import threading
import tkinter as tk
import urllib.request
import urllib.error
import urllib.parse
import webbrowser
from pathlib import Path
from tkinter import ttk

MODEL = 'llama3.2:1b'
URL = 'http://127.0.0.1:11434/api/chat'
GESPREKKEN = Path.home() / 'geheugen.json'
FEITEN = Path.home() / 'robot_feiten.json'
PIPER_PYTHON = Path.home() / 'piper-env/bin/python'
PIPER_STEM = Path.home() / 'piper-stemmen/nl_BE-nathalie-medium.onnx'

BG = '#090909'
PANEL = '#151515'
INPUT = '#292929'
BLUE = '#383838'
WHITE = '#F5F5F5'
MUTED = '#A7A7A7'
GREEN = '#E0E0E0'
USER_BUBBLE = '#F0F0F0'
ROBOT_BUBBLE = '#262626'
DARK_TEXT = '#111111'

SYSTEM = {
    'role': 'system',
    'content': (
        'Je bent een vriendelijke Vlaamse AI-robot. '
        'Antwoord kort en natuurlijk, meestal in een zin. '
        'Gebruik maximaal twee korte zinnen, tenzij om meer uitleg wordt gevraagd. '
        'Gebruik opgeslagen feiten als die relevant zijn. '
        'Verzin geen persoonlijke herinneringen.'
    ),
}


def load_json(path, default):
    if not path.exists():
        return default
    with path.open('r', encoding='utf-8') as file:
        return json.load(file)


def save_json(path, data):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    os.replace(temporary, path)



# Spotify Web API: bestuurt een bestaand Spotify Connect-apparaat.
# Er worden geen Spotify-audiofiles gedownload of lokaal gestreamd.
SPOTIFY_MAP = Path.home() / '.config/mijn_ai_robot'
SPOTIFY_CONFIG = SPOTIFY_MAP / 'spotify.json'
SPOTIFY_REDIRECT = 'http://127.0.0.1:8765/callback'
SPOTIFY_SCOPES = 'user-read-playback-state user-modify-playback-state'


class SpotifyBridge:
    """OAuth PKCE en playbackbediening met alleen Python-standaardbibliotheek."""

    def __init__(self):
        self.lock = threading.RLock()
        self.config = load_json(SPOTIFY_CONFIG, {})
        if not isinstance(self.config, dict):
            self.config = {}

    @property
    def client_id(self):
        return self.config.get('client_id', '')

    @property
    def connected(self):
        return bool(self.client_id and self.config.get('refresh_token'))

    def save(self):
        SPOTIFY_MAP.mkdir(parents=True, exist_ok=True)
        SPOTIFY_MAP.chmod(0o700)
        tmp = SPOTIFY_CONFIG.with_suffix('.json.tmp')
        with tmp.open('w', encoding='utf-8') as stream:
            json.dump(self.config, stream, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, SPOTIFY_CONFIG)

    def set_client_id(self, client_id):
        client_id = client_id.strip()
        if not re.fullmatch(r'[A-Za-z0-9]{20,80}', client_id):
            raise ValueError('Vul de Client ID in uit Spotify Developer Dashboard.')
        with self.lock:
            if client_id != self.client_id:
                self.config = {'client_id': client_id}
            self.save()

    def token_request(self, params):
        body = urllib.parse.urlencode(params).encode('ascii')
        req = urllib.request.Request(
            'https://accounts.spotify.com/api/token', data=body,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            self.fail_http(error)

    @staticmethod
    def fail_http(error):
        try:
            details = json.loads(error.read().decode('utf-8'))
            spotify_error = details.get('error', '')
            message = details.get('error_description') or (
                spotify_error.get('message') if isinstance(spotify_error, dict)
                else str(spotify_error)
            )
        except Exception:
            message = error.reason
        if error.code == 403:
            raise RuntimeError('Spotify weigert dit verzoek (403). Spotify Premium of de juiste toestemming is vereist.') from error
        if error.code == 404:
            raise RuntimeError('Geen actief afspeelapparaat. Open Spotify op je telefoon of computer en speel iets af.') from error
        if error.code == 429:
            raise RuntimeError('Te veel Spotify-verzoeken. Probeer het later opnieuw.') from error
        if error.code == 401:
            raise RuntimeError('Spotify-aanmelding verlopen. Koppel je account opnieuw.') from error
        raise RuntimeError('Spotify-fout ' + str(error.code) + ': ' + str(message)) from error

    def authenticate(self, launch_browser):
        """Achtergrondtaak; Spotify opent in browser op de Raspberry Pi."""
        if not self.client_id:
            raise RuntimeError('Vul eerst je Spotify Client ID in.')
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode('ascii')).digest()
        challenge = base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')
        state = secrets.token_urlsafe(24)
        results = {}

        class Callback(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                if url.path != '/callback':
                    self.send_error(404)
                    return
                params = urllib.parse.parse_qs(url.query)
                results['state'] = params.get('state', [None])[0]
                results['code'] = params.get('code', [None])[0]
                results['error'] = params.get('error', [None])[0]
                page = (b'<!doctype html><meta charset="utf-8">'
                        b'<h2>Spotify-aanmelding afgerond</h2>'
                        b'<p>Ga terug naar je AI-robot om het resultaat te bekijken.</p>')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, fmt, *args):
                pass

        try:
            server = http.server.HTTPServer(('127.0.0.1', 8765), Callback)
        except OSError as error:
            raise RuntimeError('Poort 8765 is bezet. Sluit een andere Spotify-aanmeldpoging.') from error
        try:
            server.timeout = 180
            params = {
                'client_id': self.client_id,
                'response_type': 'code',
                'redirect_uri': SPOTIFY_REDIRECT,
                'scope': SPOTIFY_SCOPES,
                'code_challenge_method': 'S256',
                'code_challenge': challenge,
                'state': state,
            }
            url = ('https://accounts.spotify.com/authorize?'
                   + urllib.parse.urlencode(params))
            launch_browser(url)
            server.handle_request()
        finally:
            server.server_close()
        if not results:
            raise RuntimeError('Aanmelding niet voltooid. Probeer opnieuw in de Pi-browser.')
        if results.get('state') != state:
            raise RuntimeError('Spotify-aanmelding is niet geldig (state-controle mislukt).')
        if results.get('error'):
            raise RuntimeError('Spotify-toestemming geweigerd: ' + results['error'])
        if not results.get('code'):
            raise RuntimeError('Spotify gaf geen autorisatiecode terug.')
        tokens = self.token_request({
            'client_id': self.client_id,
            'grant_type': 'authorization_code',
            'code': results['code'],
            'redirect_uri': SPOTIFY_REDIRECT,
            'code_verifier': verifier,
        })
        self.update_tokens(tokens)

    def update_tokens(self, tokens):
        with self.lock:
            self.config['access_token'] = tokens['access_token']
            if 'refresh_token' in tokens:
                self.config['refresh_token'] = tokens['refresh_token']
            self.config['expires_at'] = time.time() + int(tokens.get('expires_in', 3600))
            self.save()

    def get_token(self):
        with self.lock:
            if not self.connected:
                raise RuntimeError('Koppel eerst je Spotify-account via ☰ > Spotify.')
            if self.config.get('access_token') and time.time() < self.config.get('expires_at', 0) - 60:
                return self.config['access_token']
            try:
                fresh = self.token_request({
                    'grant_type': 'refresh_token',
                    'refresh_token': self.config['refresh_token'],
                    'client_id': self.client_id,
                })
            except RuntimeError as err:
                raise RuntimeError('Koppel Spotify opnieuw via het Spotify-menu. ' + str(err)) from err
            self.update_tokens(fresh)
            return self.config['access_token']

    def request(self, method, path, body=None, params=None):
        url = 'https://api.spotify.com/v1' + path
        if params:
            url += '?' + urllib.parse.urlencode(params)
        data = None if body is None else json.dumps(body).encode('utf-8')
        req = urllib.request.Request(url, data=data, method=method, headers={
            'Authorization': 'Bearer ' + self.get_token(),
            'Content-Type': 'application/json',
        })
        try:
            with urllib.request.urlopen(req, timeout=20) as reply:
                content = reply.read()
                return json.loads(content) if content else None
        except urllib.error.HTTPError as error:
            self.fail_http(error)

    def devices(self):
        return self.request('GET', '/me/player/devices').get('devices', [])

    def play(self, search='', device_id=None):
        params = {'device_id': device_id} if device_id else None
        search = search.strip()
        if not search:
            self.request('PUT', '/me/player/play', params=params)
            return 'Spotify speelt verder.'
        # Spotify-link of URI kan ook een album of playlist zijn.
        match = re.search(
            r'(?:spotify:(track|album|playlist):|open\.spotify\.com/(track|album|playlist)/)'
            r'([A-Za-z0-9]+)', search,
        )
        if match:
            kind = match.group(1) or match.group(2)
            uri = 'spotify:' + kind + ':' + match.group(3)
            if kind == 'track':
                self.request('PUT', '/me/player/play', body={'uris': [uri]}, params=params)
                return 'Nummer gestart op Spotify.'
            self.request('PUT', '/me/player/play', body={'context_uri': uri}, params=params)
            return 'Spotify-album of playlist gestart.'
        response = self.request('GET', '/search', params={
            'q': search, 'type': 'track', 'limit': 1,
        })
        tracks = (response or {}).get('tracks', {}).get('items', [])
        if not tracks:
            return 'Ik vond geen nummer voor: ' + search
        track = tracks[0]
        self.request('PUT', '/me/player/play', body={'uris': [track['uri']]}, params=params)
        artists = ', '.join(a.get('name', '') for a in track.get('artists', []) if a.get('name'))
        return 'Speelt: ' + track['name'] + (' van ' + artists if artists else '') + '.'

    def control(self, action, device_id=None):
        params = {'device_id': device_id} if device_id else None
        if action == 'pause':
            self.request('PUT', '/me/player/pause', params=params)
            return 'Muziek gepauzeerd.'
        if action == 'next':
            self.request('POST', '/me/player/next', params=params)
            return 'Volgend nummer.'
        if action == 'previous':
            self.request('POST', '/me/player/previous', params=params)
            return 'Vorig nummer.'
        if action == 'resume':
            return self.play('', device_id)
        raise ValueError('Onbekende Spotify-actie.')


def key_for(text):
    return text.strip().lower().replace(' ', '_')


def fact_in(text):
    cleaned = text.strip().rstrip('.!?')
    patterns = [
        (r'mijn (?:lievelingskleur|favoriete kleur) is (.+)', 'lievelingskleur'),
        (r'mijn naam is (.+)', 'naam'),
        (r'mijn hobby is (.+)', 'hobby'),
        (r'mijn favoriete game is (.+)', 'favoriete_game'),
        (r'ik woon in (.+)', 'woonplaats'),
    ]
    for pattern, key in patterns:
        match = re.fullmatch(pattern, cleaned, flags=re.IGNORECASE)
        if match:
            return key, match.group(1).strip()
    return None


def memory_answer(text, facts):
    cleaned = text.lower().strip().rstrip('?!.')
    questions = {
        'lievelingskleur': ('wat is mijn lievelingskleur', 'wat is mijn favoriete kleur'),
        'naam': ('wat is mijn naam', 'hoe heet ik'),
        'hobby': ('wat is mijn hobby',),
        'favoriete_game': ('wat is mijn favoriete game',),
        'woonplaats': ('waar woon ik',),
    }
    for key, alternatives in questions.items():
        if cleaned in alternatives:
            if key in facts:
                return 'Ik heb onthouden: ' + str(facts[key]) + '.'
            return 'Dat weet ik nog niet.'
    return None


def run_audio_command(command, cancel_event=None):
    """Uitvoering van Piper/ffplay; stop meteen bij annuleren."""
    with subprocess.Popen(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as process:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                return False
            time.sleep(0.06)
        if process.returncode != 0:
            raise subprocess.CalledProcessError(process.returncode, command)
    return not (cancel_event is not None and cancel_event.is_set())


def say(text, cancel_event=None):
    if not text.strip() or (cancel_event is not None and cancel_event.is_set()):
        return
    with tempfile.TemporaryDirectory() as folder:
        wav = str(Path(folder) / 'antwoord.wav')
        success = run_audio_command(
            [str(PIPER_PYTHON), '-m', 'piper', '-m', str(PIPER_STEM),
             '-f', wav, '--', text], cancel_event,
        )
        if success:
            run_audio_command(
                ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', wav],
                cancel_event,
            )



class ModernScrollbar(tk.Canvas):
    """Smalle scrollbar met een afgeronde, versleepbare indicator.

    Werkt met de standaard Tkinter yview/yscrollcommand-protocollen.
    Bij inhoud die volledig past, verdwijnt de schuifindicator vanzelf.
    """

    def __init__(self, master, command, background=BG):
        super().__init__(
            master, width=18, bg=background,
            highlightthickness=0, borderwidth=0, relief='flat',
            cursor='hand2', takefocus=0,
        )
        self.scroll_command = command
        self.first = 0.0
        self.last = 1.0
        self._hover = False
        self._drag_offset = None
        self._thumb_top = 0.0
        self._thumb_bottom = 0.0
        self._thumb_height = 0.0

        self.bind('<Configure>', self._draw)
        self.bind('<Enter>', self._enter)
        self.bind('<Leave>', self._leave)
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<B1-Motion>', self._drag)
        self.bind('<ButtonRelease-1>', self._release)
        self.bind('<MouseWheel>', self._wheel)
        self.bind('<Button-4>', lambda _event: self.scroll_command('scroll', -2, 'units'))
        self.bind('<Button-5>', lambda _event: self.scroll_command('scroll', 2, 'units'))

    def set(self, first, last):
        """Ontvang positie van de gekoppelde Canvas of Text."""
        self.first = max(0.0, min(1.0, float(first)))
        self.last = max(self.first, min(1.0, float(last)))
        self._draw()

    def _layout(self):
        height = max(0, self.winfo_height())
        top = 7.0
        bottom = max(top, height - 7.0)
        length = max(0.0, bottom - top)
        visible = self.last - self.first
        thumb_height = min(length, max(32.0, length * visible))
        free = max(0.0, length - thumb_height)
        position = (self.first / (1.0 - visible)) if visible < 1.0 else 0.0
        thumb_top = top + free * max(0.0, min(1.0, position))
        return top, bottom, thumb_top, thumb_height

    def _draw(self, _event=None):
        self.delete('all')
        width, height = self.winfo_width(), self.winfo_height()
        if width <= 0 or height < 22:
            return
        x = width / 2
        # Subtiele, donkere baan zonder de vierkante standaard scrollbar.
        self.create_line(
            x, 9, x, height - 9,
            fill='#252525', width=4, capstyle='round',
        )
        if self.last - self.first >= 0.999:
            self._thumb_top = self._thumb_bottom = 0.0
            return
        _top, _bottom, thumb_y, thumb_height = self._layout()
        self._thumb_top = thumb_y
        self._thumb_bottom = thumb_y + thumb_height
        self._thumb_height = thumb_height
        color = '#D1D1D1' if self._hover or self._drag_offset is not None else '#8D8D8D'
        self.create_line(
            x, thumb_y + 4, x, thumb_y + thumb_height - 4,
            fill=color, width=8, capstyle='round', tags='thumb',
        )

    def _enter(self, _event):
        self._hover = True
        self._draw()

    def _leave(self, _event):
        self._hover = False
        self._draw()

    def _press(self, event):
        if self.last - self.first >= 0.999:
            return
        if self._thumb_top <= event.y <= self._thumb_bottom:
            self._drag_offset = event.y - self._thumb_top
            self._draw()
        else:
            direction = -1 if event.y < self._thumb_top else 1
            self.scroll_command('scroll', direction, 'pages')

    def _drag(self, event):
        if self._drag_offset is None:
            return
        top, bottom, _thumb_top, thumb_height = self._layout()
        free = bottom - top - thumb_height
        visible = self.last - self.first
        if free > 0 and visible < 1:
            percent = (event.y - self._drag_offset - top) / free
            new_first = max(0.0, min(1.0, percent)) * (1.0 - visible)
            self.scroll_command('moveto', new_first)

    def _release(self, _event):
        self._drag_offset = None
        self._draw()

    def _wheel(self, event):
        if event.delta:
            step = -2 if event.delta > 0 else 2
            self.scroll_command('scroll', step, 'units')


class RoundedBubble(tk.Canvas):
    """Echte afgeronde chatballon, zonder extra Python-pakketten.

    De tekst blijft transparant boven de afgeronde achtergrond staan.
    De afmetingen passen zich aan wanneer het antwoord binnenstroomt.
    """

    def __init__(self, master, text, fill_color, text_color, wraplength):
        super().__init__(
            master, bg=BG, highlightthickness=0,
            borderwidth=0, relief='flat', takefocus=0,
        )
        self.fill_color = fill_color
        self.padding_x = 17
        self.padding_y = 12
        self.text_id = self.create_text(
            self.padding_x, self.padding_y,
            text=text if text else '...', anchor='nw',
            font=('DejaVu Sans', 12), fill=text_color,
            justify='left', width=wraplength,
        )
        self._redraw()

    def _redraw(self):
        bounding = self.bbox(self.text_id)
        if bounding is None:
            text_width, text_height = 24, 21
        else:
            text_width = max(16, bounding[2] - bounding[0])
            text_height = max(20, bounding[3] - bounding[1])

        width = text_width + self.padding_x * 2
        height = text_height + self.padding_y * 2
        self.configure(width=width, height=height)

        self.delete('rounded_back')
        radius = min(19, width // 2, height // 2)
        col = self.fill_color
        # Twee rechthoeken plus vier kwartcirkels: afgeronde hoeken.
        self.create_rectangle(
            radius, 0, width - radius, height,
            fill=col, outline=col, tags='rounded_back',
        )
        self.create_rectangle(
            0, radius, width, height - radius,
            fill=col, outline=col, tags='rounded_back',
        )
        for left in (0, width - 2 * radius):
            for top in (0, height - 2 * radius):
                self.create_oval(
                    left, top, left + 2 * radius, top + 2 * radius,
                    fill=col, outline=col, tags='rounded_back',
                )
        self.tag_lower('rounded_back')
        self.tag_raise(self.text_id)

    def set_text(self, text):
        self.itemconfigure(self.text_id, text=text if text else '...')
        self._redraw()

    def set_wraplength(self, width):
        self.itemconfigure(self.text_id, width=max(160, int(width)))
        self._redraw()


class HeaderState:
    """Kleine adapter: houdt de bestaande status- en stemknop-API intact.

    De tekst staat getekend in een Canvas om de knoppen echt afgerond te maken.
    """

    def __init__(self, redraw, text, fg=WHITE):
        self.redraw = redraw
        self.text = text
        self.fg = fg

    def configure(self, **kwargs):
        if 'text' in kwargs:
            self.text = kwargs['text']
        if 'fg' in kwargs:
            self.fg = kwargs['fg']
        self.redraw()

    def cget(self, key):
        if key == 'text':
            return self.text
        if key == 'fg':
            return self.fg
        raise KeyError(key)


class RobotWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title('Mijn AI-robot | Startmenu')
        self.root.geometry('850x600')
        self.root.minsize(440, 350)
        self.root.configure(bg=BG)
        self.root.protocol('WM_DELETE_WINDOW', self.close)

        self.events = queue.Queue()
        self.speech = queue.Queue()
        self.voice_on = True
        self.busy = False
        self.current_question = ''
        self.current_answer = ''
        self.next_request_id = 0
        self.active_request_id = None
        self.cancel_event = None
        self.response_lock = threading.Lock()
        self.active_http_response = None
        self.response_request_id = None
        self.spotify = SpotifyBridge()
        self.spotify_device_ids = []
        self.spotify_device_id = None

        try:
            self.facts = load_json(FEITEN, {})
            old = load_json(GESPREKKEN, [])
            if not isinstance(self.facts, dict) or not isinstance(old, list):
                raise ValueError('Ongeldig geheugenbestand')
            self.history = [SYSTEM.copy()] + [
                item for item in old
                if isinstance(item, dict)
                and item.get('role') in ('user', 'assistant')
                and isinstance(item.get('content'), str)
            ]
        except (OSError, ValueError, json.JSONDecodeError) as err:
            print('Geheugen kan niet worden geopend:', err)
            raise SystemExit(1)

        # Enkel berichten uit deze programma-sessie horen bij de huidige chat.
        # Oude berichten blijven volledig bewaard in geheugen.json.
        self.session_messages = []

        # Grid: header stays at top, input stays at bottom, content uses remaining space.
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)
        self.build_header()
        self.build_pages()
        self.build_input_bar()
        self.show_home()

        # Oude gesprekken niet terugzetten in de huidige chat.
        # Het openingsbericht is alleen zichtbaar en wordt niet bewaard.
        self.append_message('Robot', 'Nieuw gesprek! Waarmee kan ik je helpen?')

        threading.Thread(target=self.speech_loop, daemon=True).start()
        self._closed = False
        self._events_job = self.root.after(50, self.read_events)
        self.entry.focus_set()

    def build_header(self):
        """Zwevende, afgeronde bovenbalk met ovale menu-, status- en stemknop."""
        header_holder = tk.Frame(self.root, bg=BG)
        header_holder.grid(row=0, column=0, sticky='ew', padx=12, pady=(10, 0))
        header_holder.grid_columnconfigure(0, weight=1)

        self.header_canvas = tk.Canvas(
            header_holder, height=78, bg=BG,
            highlightthickness=0, borderwidth=0, relief='flat',
        )
        self.header_canvas.grid(row=0, column=0, sticky='ew')
        self.menu_button = self.header_canvas
        self._header_hover = ''
        self.status = HeaderState(self.draw_header, '● Klaar voor je vraag', GREEN)
        self.voice_button = HeaderState(self.draw_header, 'Stem aan')
        self.header_canvas.bind('<Configure>', self.draw_header)
        self.header_canvas.bind('<Button-1>', self.header_click)
        self.header_canvas.bind('<Motion>', self.header_hover)
        self.header_canvas.bind('<Leave>', self.header_leave)

        self.menu = tk.Menu(
            self.root, tearoff=0, bg=PANEL, fg=WHITE,
            activebackground=BLUE, activeforeground=WHITE,
            font=('DejaVu Sans', 11),
        )
        self.menu.add_command(label='1.  Muziek afspelen', command=self.menu_music)
        self.menu.add_command(label='2.  Geschiedenis', command=self.show_history)
        self.menu.add_command(label='3.  Chat', command=self.show_chat)
        self.menu.add_separator()
        self.menu.add_command(label='4.  Wat ik over jou onthoud', command=self.show_facts)

    @staticmethod
    def header_pill(canvas, x1, y1, x2, y2, color, tag):
        """Ovale vorm, zonder afbeeldingen of extra Python-bibliotheken."""
        r = (y2 - y1) / 2
        canvas.create_rectangle(
            x1 + r, y1, x2 - r, y2,
            fill=color, outline=color, tags=tag,
        )
        canvas.create_oval(
            x1, y1, x1 + 2 * r, y2,
            fill=color, outline=color, tags=tag,
        )
        canvas.create_oval(
            x2 - 2 * r, y1, x2, y2,
            fill=color, outline=color, tags=tag,
        )

    def draw_header(self, _event=None):
        canvas = self.header_canvas
        width = canvas.winfo_width()
        canvas.delete('all')
        if width < 220:
            return

        # Volledige navigatiebalk als zwevende capsule.
        self.header_pill(canvas, 2, 4, width - 2, 74, '#343434', 'bar')
        self.header_pill(canvas, 3, 5, width - 3, 73, '#171717', 'bar')

        # Menu-icoon in een aparte ronde knop.
        button_bg = '#424242' if self._header_hover == 'menu' else '#292929'
        self.header_pill(canvas, 15, 17, 61, 63, button_bg, 'menu')
        for yy in (30, 40, 50):
            canvas.create_line(
                28, yy, 47, yy, fill=WHITE, width=2.8,
                capstyle='round', tags='menu',
            )

        # Titel en subtitel; extra ruimte voor het rechter knoppenpaneel.
        canvas.create_text(
            78, 30, text='Mijn AI-robot', anchor='w',
            fill=WHITE, font=('DejaVu Sans', 14, 'bold'), tags='title',
        )
        canvas.create_text(
            79, 51, text='JOUW LOKALE ASSISTENT', anchor='w',
            fill='#969696', font=('DejaVu Sans', 8, 'bold'), tags='title',
        )

        # Witte stemcapsule rechts; zwart = uitgeschakeld.
        voice_x1, voice_x2 = width - 149, width - 18
        voice_fill = '#DEDEDE' if self.voice_on else '#282828'
        if self._header_hover == 'voice':
            voice_fill = '#FFFFFF' if self.voice_on else '#3A3A3A'
        self.header_pill(
            canvas, voice_x1, 17, voice_x2, 62,
            voice_fill, 'voice',
        )
        ink = '#151515' if self.voice_on else WHITE
        # Speaker-icon: klein blok + luidsprekerkegel + geluidsgolven.
        ix = voice_x1 + 18
        canvas.create_polygon(
            ix, 37, ix + 5, 37, ix + 13, 30,
            ix + 13, 49, ix + 5, 43, ix, 43,
            fill=ink, outline=ink, tags='voice',
        )
        if self.voice_on:
            canvas.create_arc(
                ix + 5, 29, ix + 28, 50,
                start=298, extent=124, style='arc',
                outline=ink, width=2, tags='voice',
            )
        else:
            canvas.create_line(
                ix + 1, 50, ix + 24, 28,
                fill=ink, width=2.3, capstyle='round', tags='voice',
            )
        canvas.create_text(
            voice_x1 + 49, 39,
            text='Stem aan' if self.voice_on else 'Stem uit',
            fill=ink, anchor='w',
            font=('DejaVu Sans', 10, 'bold'), tags='voice',
        )

        # Uitgebreide statuscapsule op brede schermen; compacte stip op kleine.
        state_color = self.status.fg
        # Leg de kleur zo vast dat status ook bij fouten goed zichtbaar blijft.
        if state_color.upper() in ('#E0E0E0', '#F5F5F5', '#BBBBBB'):
            state_color = '#DFDFDF'
        state_text = self.status.text.removeprefix('●').strip()
        names = {
            'Klaar voor je vraag': 'Klaar',
            'Robot denkt...': 'Antwoord maken',
            'Antwoord gestopt': 'Gestopt',
            'Opslaan mislukt': 'Opslagfout',
            'Verbindingsprobleem': 'Verbinding weg',
        }
        state_text = names.get(state_text, state_text)
        if width >= 685:
            sx1, sx2 = width - 304, width - 158
            self.header_pill(canvas, sx1, 19, sx2, 60, '#262626', 'status')
            canvas.create_oval(
                sx1 + 15, 35, sx1 + 23, 43,
                fill=state_color, outline=state_color, tags='status',
            )
            canvas.create_text(
                sx1 + 33, 39, text=state_text[:18], anchor='w',
                fill='#DEDEDE', font=('DejaVu Sans', 9), tags='status',
            )
        else:
            # Op een kleine Pi Connect-vensterbreedte toont een stip de status.
            canvas.create_oval(
                voice_x1 - 20, 35, voice_x1 - 12, 43,
                fill=state_color, outline=state_color, tags='status',
            )

    def header_hit(self, x, y):
        width = self.header_canvas.winfo_width()
        if 17 <= y <= 63 and 15 <= x <= 61:
            return 'menu'
        if 17 <= y <= 62 and width - 149 <= x <= width - 18:
            return 'voice'
        return ''

    def header_click(self, event):
        hit = self.header_hit(event.x, event.y)
        if hit == 'menu':
            self.open_menu()
        elif hit == 'voice':
            self.toggle_voice()

    def header_hover(self, event):
        hit = self.header_hit(event.x, event.y)
        if hit != self._header_hover:
            self._header_hover = hit
            self.header_canvas.configure(cursor='hand2' if hit else 'arrow')
            self.draw_header()

    def header_leave(self, _event=None):
        if self._header_hover:
            self._header_hover = ''
            self.header_canvas.configure(cursor='arrow')
            self.draw_header()

    def open_menu(self):
        try:
            self.menu.tk_popup(
                self.header_canvas.winfo_rootx() + 16,
                self.header_canvas.winfo_rooty() + 65,
            )
        finally:
            self.menu.grab_release()

    def build_pages(self):
        self.pages = tk.Frame(self.root, bg=BG)
        self.pages.grid(row=1, column=0, sticky='nsew', padx=14, pady=12)
        self.pages.grid_rowconfigure(0, weight=1)
        self.pages.grid_columnconfigure(0, weight=1)

        # Startscherm met drie grote keuzes, ook zichtbaar bij opstarten.
        self.home_page = tk.Frame(self.pages, bg=BG)
        self.home_page.grid(row=0, column=0, sticky='nsew')
        self.build_home_page()

        # Chatballonnen: vragen rechts, antwoorden links.
        self.chat_page = tk.Frame(self.pages, bg=BG)
        self.chat_page.grid(row=0, column=0, sticky='nsew')
        self.chat_canvas = tk.Canvas(
            self.chat_page, bg=BG, highlightthickness=0, borderwidth=0
        )
        self.chat_scroll = ModernScrollbar(
            self.chat_page, command=self.chat_canvas.yview, background=BG
        )
        self.chat_canvas.configure(yscrollcommand=self.chat_scroll.set)
        self.chat_scroll.pack(side='right', fill='y')
        self.chat_canvas.pack(side='left', fill='both', expand=True)
        self.message_area = tk.Frame(self.chat_canvas, bg=BG)
        self.chat_window = self.chat_canvas.create_window(
            (0, 0), window=self.message_area, anchor='nw'
        )
        self.message_area.bind(
            '<Configure>',
            lambda _event: self.chat_canvas.configure(
                scrollregion=self.chat_canvas.bbox('all')
            )
        )
        self.chat_canvas.bind('<Configure>', self._resize_chat)
        self.chat_canvas.bind('<MouseWheel>', self._chat_mousewheel)
        self.chat_canvas.bind('<Button-4>', lambda _event: self.chat_canvas.yview_scroll(-2, 'units'))
        self.chat_canvas.bind('<Button-5>', lambda _event: self.chat_canvas.yview_scroll(2, 'units'))
        self.bubble_labels = []
        self.answer_label = None
        self.answer_text = ''

        self.memory_page = tk.Frame(self.pages, bg=PANEL)
        self.memory_page.grid(row=0, column=0, sticky='nsew')
        tk.Label(self.memory_page, text='Geschiedenis', fg=WHITE,
                 bg=PANEL, font=('DejaVu Sans', 17, 'bold')).pack(
                     anchor='w', padx=16, pady=(16, 8))
        tk.Label(self.memory_page,
                 text='Alle bewaarde gesprekken. Opgeslagen feiten vind je bij Over mij.',
                 fg=MUTED, bg=PANEL,
                 font=('DejaVu Sans', 10)).pack(anchor='w', padx=16, pady=(0, 9))
        history_view = tk.Frame(self.memory_page, bg=PANEL)
        self.memory_text = tk.Text(
            history_view, wrap='word', bg=PANEL, fg=WHITE,
            font=('DejaVu Sans', 12), relief='flat', borderwidth=0,
            highlightthickness=0, padx=16, pady=8, state='disabled',
            insertbackground=WHITE,
        )
        self.memory_scroll = ModernScrollbar(
            history_view, command=self.memory_text.yview, background=PANEL
        )
        self.memory_text.configure(yscrollcommand=self.memory_scroll.set)
        self.memory_scroll.pack(side='right', fill='y')
        self.memory_text.pack(side='left', fill='both', expand=True)
        tk.Button(self.memory_page, text='← Terug naar vragen stellen',
                  bg=BLUE, fg=WHITE, relief='flat', pady=9,
                  command=self.show_chat).pack(side='bottom', fill='x', padx=16, pady=12)
        history_view.pack(side='top', fill='both', expand=True)

        # Afzonderlijke pagina voor persoonlijke feiten die de robot onthoudt.
        self.facts_page = tk.Frame(self.pages, bg=PANEL)
        self.facts_page.grid(row=0, column=0, sticky='nsew')
        tk.Label(
            self.facts_page, text='Wat ik over jou onthoud',
            fg=WHITE, bg=PANEL, font=('DejaVu Sans', 17, 'bold'),
        ).pack(anchor='w', padx=16, pady=(16, 8))
        tk.Label(
            self.facts_page,
            text='Dit zijn de feiten die je AI ook na het opnieuw opstarten onthoudt.',
            fg=MUTED, bg=PANEL, wraplength=480, justify='left',
            font=('DejaVu Sans', 10),
        ).pack(anchor='w', padx=16, pady=(0, 9))
        facts_view = tk.Frame(self.facts_page, bg=PANEL)
        self.facts_text = tk.Text(
            facts_view, wrap='word', bg=PANEL, fg=WHITE,
            font=('DejaVu Sans', 12), relief='flat', borderwidth=0,
            highlightthickness=0, padx=16, pady=8, state='disabled',
            insertbackground=WHITE,
        )
        self.facts_scroll = ModernScrollbar(
            facts_view, command=self.facts_text.yview, background=PANEL
        )
        self.facts_text.configure(yscrollcommand=self.facts_scroll.set)
        self.facts_scroll.pack(side='right', fill='y')
        self.facts_text.pack(side='left', fill='both', expand=True)
        tk.Button(
            self.facts_page, text='← Terug naar chat',
            bg=BLUE, fg=WHITE, relief='flat', pady=9,
            command=self.show_chat,
        ).pack(side='bottom', fill='x', padx=16, pady=12)
        facts_view.pack(side='top', fill='both', expand=True)

        # Spotify-tabblad via het menu linksboven.
        self.spotify_page = tk.Frame(self.pages, bg=PANEL)
        self.spotify_page.grid(row=0, column=0, sticky='nsew')
        self.build_spotify_page()

    def build_home_page(self):
        # Geen extra bibliotheken: grote, duidelijke zwart-witte knoppen.
        main = tk.Frame(self.home_page, bg=BG)
        main.place(relx=0.5, rely=0.50, anchor='center', relwidth=0.82)
        tk.Label(
            main, text='Welkom bij je AI-robot', fg=WHITE, bg=BG,
            font=('DejaVu Sans', 18, 'bold'),
        ).pack(pady=(0, 8))
        tk.Label(
            main, text='Wat wil je doen?', fg=MUTED, bg=BG,
            font=('DejaVu Sans', 11),
        ).pack(pady=(0, 12))
        buttons = (
            ('Muziek afspelen', self.menu_music),
            ('Geschiedenis', self.show_history),
            ('Chat', self.show_chat),
        )
        for label, callback in buttons:
            tk.Button(
                main, text=label, command=callback,
                bg=ROBOT_BUBBLE, fg=WHITE,
                activebackground='#3B3B3B', activeforeground=WHITE,
                relief='flat', bd=0, font=('DejaVu Sans', 12, 'bold'),
                padx=18, pady=9, cursor='hand2',
            ).pack(fill='x', pady=6)

    def show_home(self):
        self.home_page.tkraise()
        self.input_bar.grid_remove()

    def show_history(self):
        # Gesprekken staan alleen op deze pagina, niet in de nieuwe chat.
        self.memory_page.tkraise()
        self.input_bar.grid_remove()
        items = self.history[1:]
        lines = ['GESPREKSGESCHIEDENIS', '']
        if not items:
            lines.append('Je hebt nog geen opgeslagen gesprekken.')
        else:
            for item in items:
                name = 'Jij' if item['role'] == 'user' else 'Robot'
                lines.append(name + ': ' + item['content'].strip())
                lines.append('')
        self.memory_text.configure(state='normal')
        self.memory_text.delete('1.0', 'end')
        self.memory_text.insert('end', '\n'.join(lines))
        self.memory_text.configure(state='disabled')
        self.memory_text.yview_moveto(0)

    def show_facts(self):
        # Zelfde robot_feiten.json als in vorige GUI-versies.
        self.facts_page.tkraise()
        self.input_bar.grid_remove()
        lines = []
        if not self.facts:
            lines.append('Ik heb nog geen persoonlijke feiten opgeslagen.')
            lines.append('')
        else:
            for key, value in sorted(self.facts.items()):
                name = key.replace('_', ' ').capitalize()
                lines.append(name + ': ' + str(value))
                lines.append('')
        lines.extend([
            '',
            'IETS LATEN ONTHOUDEN',
            'Typ in Chat bijvoorbeeld: onthoud hobby = gamen',
            '',
            'IETS VERGETEN',
            'Typ in Chat bijvoorbeeld: vergeet hobby',
        ])
        self.facts_text.configure(state='normal')
        self.facts_text.delete('1.0', 'end')
        self.facts_text.insert('end', '\n'.join(lines))
        self.facts_text.configure(state='disabled')
        self.facts_text.yview_moveto(0)

    def menu_music(self):
        # Eén knop opent de muziekpagina en probeert Spotify te hervatten.
        self.show_spotify()
        self.soloist_action('play')

    def soloist_action(self, action, chat_question=None):
        # Spotify Soloist speelt rechtstreeks via de Raspberry Pi.
        try:
            self.spotify_message.configure(
                text='Muziek bedienen via deze Raspberry Pi...', fg=MUTED
            )
        except tk.TclError:
            pass

        def worker():
            commands = {
                'play': 'play', 'resume': 'play',
                'pause': 'pause', 'next': 'next',
                'previous': 'prev',
            }
            command = commands.get(action)
            if not command:
                self.events.put(('spotify_action_done', 'Onbekende muziekopdracht.', chat_question, False))
                return
            try:
                if command == 'play':
                    activated = subprocess.run(
                        ['/usr/local/bin/soloist', 'ctl', 'activate'],
                        capture_output=True, text=True, timeout=12,
                    )
                    if activated.returncode != 0:
                        raise RuntimeError(
                            activated.stderr.strip() or 'Kon Spotify niet naar de Pi overschakelen.'
                        )
                reply = subprocess.run(
                    ['/usr/local/bin/soloist', 'ctl', command],
                    capture_output=True, text=True, timeout=12,
                )
                if reply.returncode != 0:
                    detail = reply.stderr.strip() or reply.stdout.strip()
                    raise RuntimeError(detail or 'Spotify Soloist is niet beschikbaar.')
                result = {
                    'play': 'Spotify speelt af op de Raspberry Pi.',
                    'resume': 'Spotify speelt verder op de Raspberry Pi.',
                    'pause': 'Muziek gepauzeerd.',
                    'next': 'Volgend nummer.',
                    'previous': 'Vorig nummer.',
                }[action]
                self.events.put(('spotify_action_done', result, chat_question, True))
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as err:
                if action in ('play', 'resume'):
                    text = (
                        'Kan nog geen muziek hervatten. Start op je telefoon een liedje, '
                        'kies Mijn AI Robot als afspeelapparaat en probeer opnieuw. '
                        'Controleer ook of Soloist automatisch draait met --ws. '
                        + str(err)
                    )
                else:
                    text = 'Spotify Soloist reageert niet: ' + str(err)
                self.events.put(('spotify_action_done', text, chat_question, False))

        threading.Thread(target=worker, daemon=True).start()

    def build_spotify_page(self):
        # Scrollbaar op kleine Raspberry Pi-schermen.
        canvas = tk.Canvas(self.spotify_page, bg=PANEL, highlightthickness=0)
        scrollbar = ModernScrollbar(
            self.spotify_page, command=canvas.yview, background=PANEL
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        content = tk.Frame(canvas, bg=PANEL)
        embedded = canvas.create_window((0, 0), window=content, anchor='nw')
        content.bind('<Configure>',
                     lambda _event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',
                    lambda event: canvas.itemconfigure(embedded, width=event.width))
        canvas.bind('<MouseWheel>',
                    lambda event: canvas.yview_scroll(-int(event.delta / 120), 'units'))
        canvas.bind('<Button-4>', lambda _event: canvas.yview_scroll(-2, 'units'))
        canvas.bind('<Button-5>', lambda _event: canvas.yview_scroll(2, 'units'))

        tk.Label(content, text='Muziek afspelen', bg=PANEL, fg=WHITE,
                 font=('DejaVu Sans', 17, 'bold')).pack(anchor='w', pady=(0, 5))
        tk.Label(content,
                 text='Spotify Soloist speelt af via de hoofdtelefoon van je Raspberry Pi.',
                 bg=PANEL, fg=MUTED, wraplength=500, justify='left',
                 font=('DejaVu Sans', 10)).pack(anchor='w', pady=(0, 8))

        self.spotify_message = tk.Label(
            content, text='Nog niet verbonden.' if not self.spotify.connected
            else 'Account eerder gekoppeld. Kies een apparaat.',
            bg=PANEL, fg=GREEN if self.spotify.connected else MUTED,
            justify='left', wraplength=520, font=('DejaVu Sans', 10),
        )
        self.spotify_message.pack(anchor='w', pady=(0, 10))

        local_buttons = tk.Frame(content, bg=PANEL)
        local_buttons.pack(fill='x', pady=(0, 12))
        for title, action in (
            ('Afspelen', 'play'),
            ('Pauze', 'pause'),
            ('Volgende', 'next'),
            ('Vorige', 'previous'),
        ):
            tk.Button(
                local_buttons, text=title, command=lambda a=action: self.soloist_action(a),
                bg=INPUT, fg=WHITE, relief='flat', padx=10, pady=9,
            ).pack(side='left', padx=(0, 6), pady=3)

        tk.Label(content, text='Zoekfunctie via Spotify Web API:',
                 bg=PANEL, fg=MUTED,
                 font=('DejaVu Sans', 10)).pack(anchor='w', pady=(5, 6))
        tk.Label(content, text='Client ID (Spotify Developer Dashboard):',
                 bg=PANEL, fg=WHITE).pack(anchor='w')
        self.spotify_client_entry = tk.Entry(
            content, bg=INPUT, fg=WHITE, insertbackground=WHITE,
            font=('DejaVu Sans', 11), relief='flat',
        )
        self.spotify_client_entry.pack(fill='x', ipady=7, pady=(4, 8))
        self.spotify_client_entry.insert(0, self.spotify.client_id)

        tk.Button(content, text='Open Spotify Developer Dashboard',
                  command=lambda: webbrowser.open('https://developer.spotify.com/dashboard'),
                  bg=INPUT, fg=WHITE, relief='flat', padx=9, pady=5).pack(
                      anchor='w', pady=(0, 10))

        buttons = tk.Frame(content, bg=PANEL)
        buttons.pack(fill='x', pady=(0, 10))
        tk.Button(buttons, text='🔗 Spotify koppelen', bg=BLUE,
                  fg=WHITE, relief='flat', padx=10, pady=8,
                  command=self.spotify_connect).pack(side='left', padx=(0, 8))
        tk.Button(buttons, text='↻ Apparaten zoeken', bg=INPUT,
                  fg=WHITE, relief='flat', padx=10, pady=8,
                  command=self.spotify_refresh_devices).pack(side='left')

        tk.Label(content, text='Afspeelapparaat:', bg=PANEL, fg=WHITE).pack(anchor='w')
        self.spotify_device_var = tk.StringVar(value='Actief apparaat')
        self.spotify_device_box = ttk.Combobox(
            content, textvariable=self.spotify_device_var,
            state='readonly', values=['Actief apparaat'],
        )
        self.spotify_device_box.pack(fill='x', ipady=5, pady=(4, 12))
        self.spotify_device_box.bind('<<ComboboxSelected>>', self.spotify_select_device)

        tk.Label(content, text='Zoek een nummer of plak een Spotify-link:',
                 bg=PANEL, fg=WHITE).pack(anchor='w')
        self.spotify_search_entry = tk.Entry(
            content, bg=INPUT, fg=WHITE, insertbackground=WHITE,
            relief='flat', font=('DejaVu Sans', 11),
        )
        self.spotify_search_entry.pack(fill='x', ipady=8, pady=(4, 8))
        self.spotify_search_entry.bind('<Return>', lambda _: self.spotify_start())

        music_buttons = tk.Frame(content, bg=PANEL)
        music_buttons.pack(fill='x')
        for name, fn in (
            ('▶ Speel af', self.spotify_start),
            ('⏸ Pauze', lambda: self.spotify_action('pause')),
            ('⏮ Vorige', lambda: self.spotify_action('previous')),
            ('⏭ Volgende', lambda: self.spotify_action('next')),
        ):
            tk.Button(music_buttons, text=name, command=fn, bg=BLUE,
                      fg=WHITE, relief='flat', padx=8, pady=8).pack(
                          side='left', padx=(0, 6), pady=4)

        tk.Button(content, text='← Terug naar chat',
                  bg=INPUT, fg=WHITE, relief='flat', pady=9,
                  command=self.show_chat).pack(fill='x', padx=16, pady=(14, 14))

    def show_spotify(self):
        self.spotify_page.tkraise()
        self.input_bar.grid_remove()
        self.spotify_search_entry.focus_set()
        if self.spotify.connected:
            self.spotify_refresh_devices()

    def spotify_select_device(self, _=None):
        index = self.spotify_device_box.current()
        self.spotify_device_id = (
            self.spotify_device_ids[index] if 0 <= index < len(self.spotify_device_ids)
            else None
        )

    def spotify_connect(self):
        client_id = self.spotify_client_entry.get().strip()
        try:
            self.spotify.set_client_id(client_id)
        except ValueError as err:
            self.spotify_message.configure(text=str(err), fg='#D5D5D5')
            return
        self.spotify_message.configure(text='Aanmeldvenster wordt geopend...', fg=MUTED)
        threading.Thread(target=self._spotify_connect_worker, daemon=True).start()

    def _spotify_connect_worker(self):
        try:
            self.spotify.authenticate(lambda url: self.events.put(('spotify_browser', url)))
            self.events.put(('spotify_status', 'Spotify succesvol gekoppeld!', True))
            self._spotify_devices_worker()
        except Exception as err:
            self.events.put(('spotify_status', str(err), False))

    def spotify_refresh_devices(self):
        threading.Thread(target=self._spotify_devices_worker, daemon=True).start()

    def _spotify_devices_worker(self):
        try:
            devices = self.spotify.devices()
            self.events.put(('spotify_devices', devices))
        except Exception as err:
            self.events.put(('spotify_status', str(err), False))

    def spotify_start(self):
        search = self.spotify_search_entry.get().strip()
        if search:
            self.spotify_action('play', search)
        else:
            self.soloist_action('play')

    def spotify_action(self, action, search='', chat_question=None):
        if action in ('pause', 'next', 'previous', 'resume'):
            self.soloist_action(action, chat_question=chat_question)
            return
        if not search.strip():
            self.soloist_action('play', chat_question=chat_question)
            return
        if not self.spotify.connected:
            text = 'Koppel eerst je Spotify-account via ☰ > Spotify.'
            if chat_question is None:
                self.spotify_message.configure(text=text, fg='#D5D5D5')
            else:
                self.append_message('Robot', text)
            return
        device_id = self.spotify_device_id
        self.spotify_message.configure(text='Spotify-opdracht uitvoeren...', fg=MUTED)

        def worker():
            try:
                chosen_device = device_id
                if not chosen_device:
                    # Gebruik vanzelf de Spotify Soloist-speler op de Pi,
                    # nooit ongemerkt de telefoon als muziekdoel.
                    devices = self.spotify.devices()
                    for d in devices:
                        if (d.get('id') and not d.get('is_restricted')
                                and ('mijn ai robot' in d.get('name', '').lower()
                                     or 'soloist' in d.get('name', '').lower())):
                            chosen_device = d['id']
                            break
                    if not chosen_device:
                        raise RuntimeError(
                            'Mijn AI Robot is niet zichtbaar bij Spotify. '
                            'Start Soloist en kies de Pi eenmaal via Spotify op je telefoon.'
                        )
                if action == 'play':
                    answer = self.spotify.play(search, chosen_device)
                else:
                    answer = self.spotify.control(action, chosen_device)
                self.events.put(('spotify_action_done', answer, chat_question, True))
            except Exception as err:
                self.events.put(('spotify_action_done', str(err), chat_question, False))

        threading.Thread(target=worker, daemon=True).start()

    def detect_spotify_command(self, text):
        lower = text.lower().strip().rstrip('.!?')
        if lower in ('spotify', 'muziek', 'open spotify'):
            return ('open', '')
        if lower in ('pauzeer', 'pauzeer muziek', 'stop muziek', 'pauzeer spotify'):
            return ('pause', '')
        if lower in ('volgend nummer', 'volgende nummer', 'volgende liedje',
                     'spotify volgende', 'volgend liedje'):
            return ('next', '')
        if lower in ('vorig nummer', 'vorige nummer', 'vorig liedje',
                     'spotify vorige'):
            return ('previous', '')
        if lower in ('speel verder', 'hervat muziek', 'speel muziek verder',
                     'hervat spotify', 'speel muziek'):
            return ('resume', '')
        match = re.match(r'^(?:spotify\s+)?speel (?:het nummer |het liedje |nummer |liedje )?(.+)$',
                         text, flags=re.IGNORECASE)
        if match:
            return ('play', match.group(1).strip())
        return None

    def build_input_bar(self):
        """Ovaal vraagveld met ronde pijl en werkende vierkante stopknop."""
        self.input_bar = tk.Frame(self.root, bg=BG)
        self.input_bar.grid(row=2, column=0, sticky='ew', padx=16, pady=(0, 12))
        self.input_bar.grid_columnconfigure(0, weight=1)

        self.input_shell = tk.Canvas(
            self.input_bar, bg=BG, height=62, borderwidth=0,
            highlightthickness=0, relief='flat',
        )
        self.input_shell.grid(row=0, column=0, sticky='ew')

        self.entry = tk.Entry(
            self.input_shell, font=('DejaVu Sans', 12),
            bg=INPUT, fg=WHITE, insertbackground=WHITE,
            relief='flat', borderwidth=0, highlightthickness=0,
        )
        self.entry_window = self.input_shell.create_window(
            26, 31, window=self.entry, anchor='w', width=340, height=30
        )
        self.entry.bind('<Return>', lambda _event: self.send())

        self.send_button = tk.Canvas(
            self.input_shell, width=46, height=46, bg=INPUT,
            borderwidth=0, highlightthickness=0, cursor='hand2',
        )
        self.send_button_window = self.input_shell.create_window(
            400, 31, window=self.send_button, anchor='center',
            width=46, height=46,
        )
        self.send_button.bind('<Button-1>', self.on_send_button)
        self.send_button.bind('<Enter>', lambda _event: self.draw_send_icon(True))
        self.send_button.bind('<Leave>', lambda _event: self.draw_send_icon(False))
        self.input_shell.bind('<Configure>', self.draw_input_shell)

        self.input_hint = tk.Label(
            self.input_bar,
            text='Enter om te versturen  |  Vierkant om te stoppen',
            fg=MUTED, bg=BG, font=('DejaVu Sans', 9),
        )
        self.input_hint.grid(row=1, column=0, sticky='w', padx=16, pady=(4, 0))
        self.draw_send_icon()

    @staticmethod
    def capsule(canvas, x1, y1, x2, y2, color, tag):
        """Teken een afgeronde capsule met twee halve cirkels."""
        radius = (y2 - y1) / 2
        canvas.create_rectangle(
            x1 + radius, y1, x2 - radius, y2,
            fill=color, outline=color, tags=tag,
        )
        canvas.create_oval(
            x1, y1, x1 + radius * 2, y2,
            fill=color, outline=color, tags=tag,
        )
        canvas.create_oval(
            x2 - radius * 2, y1, x2, y2,
            fill=color, outline=color, tags=tag,
        )

    def draw_input_shell(self, event=None):
        width = self.input_shell.winfo_width()
        if width < 130:
            return
        self.input_shell.delete('capsule')
        self.capsule(self.input_shell, 1, 1, width - 2, 61, '#454545', 'capsule')
        self.capsule(self.input_shell, 3, 3, width - 4, 59, INPUT, 'capsule')
        self.input_shell.tag_lower('capsule')
        self.input_shell.coords(self.entry_window, 25, 31)
        self.input_shell.itemconfigure(
            self.entry_window, width=max(70, width - 112)
        )
        self.input_shell.coords(self.send_button_window, width - 33, 31)

    def draw_send_icon(self, hovered=False):
        """Pijltje bij klaar; een gevuld vierkant tijdens een antwoord."""
        canvas = self.send_button
        canvas.delete('all')
        base = '#DADADA' if hovered else '#F5F5F5'
        canvas.create_oval(2, 2, 44, 44, fill=base, outline=base)
        if self.busy:
            canvas.create_rectangle(
                16, 16, 30, 30, fill='#151515', outline='#151515'
            )
        else:
            canvas.create_line(
                23, 31, 23, 15, fill='#151515', width=3, capstyle='round'
            )
            canvas.create_line(
                15, 23, 23, 15, 31, 23, fill='#151515',
                width=3, capstyle='round', joinstyle='round',
            )

    def on_send_button(self, _event=None):
        if self.busy:
            self.stop_response()
        else:
            self.send()

    def stop_response(self):
        """Annuleer Ollama en de eventuele Piper-audio."""
        if not self.busy:
            return
        if self.cancel_event is not None:
            self.cancel_event.set()
        with self.response_lock:
            response = (
                self.active_http_response
                if self.response_request_id == self.active_request_id else None
            )
        if response is not None:
            # Blokkeer de Tkinter-interface niet op het sluiten van de socket.
            threading.Thread(target=response.close, daemon=True).start()

        if self.answer_label is not None and not self.answer_text.strip():
            self.answer_label.set_text('Antwoord gestopt.')
        elif self.answer_text.strip():
            try:
                self.store_chat(self.current_question, self.answer_text)
            except OSError as err:
                print('Opslaan van gedeeltelijk antwoord mislukte:', err)
        self.answer_label = None
        self.answer_text = ''
        self.busy = False
        self.active_request_id = None
        self.status.configure(text='● Antwoord gestopt', fg=MUTED)
        self.draw_send_icon()
        self.entry.focus_set()

    def show_chat(self):
        self.chat_page.tkraise()
        self.input_bar.grid()
        self.entry.focus_set()

    def show_memory(self):
        # Het commando 'geheugen' toont nu de opgeslagen feiten.
        self.show_facts()

    def toggle_voice(self):
        self.voice_on = not self.voice_on
        self.voice_button.configure(text='Stem aan' if self.voice_on else 'Stem uit')
        self.status.configure(text='● Stem aan' if self.voice_on else '● Stem uit')

    def _resize_chat(self, event):
        self.chat_canvas.itemconfigure(self.chat_window, width=event.width)
        self._resize_bubbles()

    def _resize_bubbles(self):
        width = max(160, min(600, self.chat_canvas.winfo_width() - 100))
        for bubble in self.bubble_labels:
            if bubble.winfo_exists():
                bubble.set_wraplength(width)

    def _chat_mousewheel(self, event):
        self.chat_canvas.yview_scroll(-int(event.delta / 120), 'units')

    def _scroll_chat(self):
        self.chat_canvas.update_idletasks()
        self.chat_canvas.yview_moveto(1.0)

    def _new_bubble(self, author, message):
        is_user = author == 'Jij'
        row = tk.Frame(self.message_area, bg=BG)
        row.pack(fill='x', padx=16, pady=10)
        side = 'right' if is_user else 'left'
        anchor = 'e' if is_user else 'w'

        # De gebruiker rechts, de robot links. Echte afgeronde randen.
        wraplength = max(160, min(600, self.chat_canvas.winfo_width() - 100))
        holder = tk.Frame(row, bg=BG)
        holder.pack(side=side, anchor=anchor)
        tk.Label(
            holder, text='Jij' if is_user else 'Robot',
            bg=BG, fg=MUTED, font=('DejaVu Sans', 9)
        ).pack(anchor=anchor, pady=(0, 5))
        bubble = RoundedBubble(
            holder, text=message,
            fill_color=USER_BUBBLE if is_user else ROBOT_BUBBLE,
            text_color=DARK_TEXT if is_user else WHITE,
            wraplength=wraplength,
        )
        bubble.pack(anchor=anchor)
        # Ook scrollen wanneer de aanwijzer boven een bericht staat.
        bubble.bind('<MouseWheel>', self._chat_mousewheel)
        bubble.bind('<Button-4>', lambda _event: self.chat_canvas.yview_scroll(-2, 'units'))
        bubble.bind('<Button-5>', lambda _event: self.chat_canvas.yview_scroll(2, 'units'))
        self.bubble_labels.append(bubble)
        self.root.after_idle(self._scroll_chat)
        return bubble

    def append_message(self, author, text):
        self._new_bubble(author, text)

    def begin_answer(self):
        self.answer_text = ''
        self.answer_label = self._new_bubble('Robot', '...')

    def append_answer(self, text):
        if self.answer_label is None:
            self.begin_answer()
        # Bestaande afsluitende lege regels uit de stream-handler negeren.
        # Lege streamingstukjes zijn normaal en mogen de ballon niet resetten.
        if not text:
            return
        self.answer_text += text
        self.answer_label.set_text(self.answer_text)
        self.root.after_idle(self._scroll_chat)

    def store_chat(self, question, answer):
        new_messages = [
            {'role': 'user', 'content': question},
            {'role': 'assistant', 'content': answer},
        ]
        new_history = self.history + new_messages
        save_json(GESPREKKEN, new_history)
        self.history = new_history
        self.session_messages.extend(new_messages)

    def direct_reply(self, question, answer):
        self.append_message('Robot', answer)
        try:
            self.store_chat(question, answer)
        except OSError as err:
            self.status.configure(text='● Opslaan mislukt')
            print('Geheugenfout:', err)
        if self.voice_on:
            self.speech.put((answer, None))

    def send(self):
        if self.busy:
            return
        question = self.entry.get().strip()
        if not question:
            return
        self.entry.delete(0, 'end')
        self.append_message('Jij', question)
        lower = question.lower()

        music_command = self.detect_spotify_command(question)
        if music_command:
            action, song = music_command
            if action == 'open':
                self.show_spotify()
            else:
                self.spotify_action(action, song, chat_question=question)
            return

        if lower == 'geheugen':
            self.show_memory()
            return

        if lower.startswith('onthoud '):
            value = question[8:].strip()
            if '=' not in value:
                self.append_message('Robot', 'Gebruik: onthoud hobby = gamen')
                return
            key, answer = value.split('=', 1)
            key, answer = key_for(key), answer.strip()
            if not key or not answer:
                self.append_message('Robot', 'Geef een onderwerp en een waarde.')
                return
            self.facts[key] = answer
            save_json(FEITEN, self.facts)
            self.direct_reply(question, 'Oké, dat onthoud ik!')
            return

        if lower.startswith('vergeet '):
            key = key_for(question[8:])
            if key in self.facts:
                del self.facts[key]
                save_json(FEITEN, self.facts)
                answer = 'Dat feit heb ik verwijderd.'
            else:
                answer = 'Dat feit staat niet in mijn geheugen.'
            self.direct_reply(question, answer)
            return

        fact = fact_in(question)
        if fact:
            key, value = fact
            self.facts[key] = value
            save_json(FEITEN, self.facts)
            self.direct_reply(question, 'Oké, dat onthoud ik!')
            return

        remembered = memory_answer(question, self.facts)
        if remembered is not None:
            self.direct_reply(question, remembered)
            return

        context = [SYSTEM.copy(), {
            'role': 'system',
            'content': 'Opgeslagen feiten over de gebruiker: ' +
                       json.dumps(self.facts, ensure_ascii=False),
        }]
        # Alleen het huidige gesprek als context, plus blijvend onthouden feiten.
        context.extend(self.session_messages[-12:])
        context.append({'role': 'user', 'content': question})

        self.busy = True
        self.current_question = question
        self.next_request_id += 1
        request_id = self.next_request_id
        self.active_request_id = request_id
        self.cancel_event = threading.Event()
        self.status.configure(text='● Robot denkt...', fg='#BBBBBB')
        self.draw_send_icon()
        self.begin_answer()
        threading.Thread(
            target=self.ask_ollama,
            args=(request_id, question, context, self.cancel_event),
            daemon=True,
        ).start()

    def ask_ollama(self, request_id, question, context, cancel_event):
        buffer = ''
        whole = ''
        try:
            body = json.dumps({
                'model': MODEL, 'messages': context, 'stream': True,
                'options': {'temperature': 0.2, 'num_predict': 70},
            }).encode('utf-8')
            request = urllib.request.Request(
                URL, data=body,
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(request, timeout=300) as response:
                with self.response_lock:
                    if not cancel_event.is_set():
                        self.active_http_response = response
                        self.response_request_id = request_id
                for line in response:
                    if cancel_event.is_set():
                        return
                    if not line.strip():
                        continue
                    item = json.loads(line.decode('utf-8'))
                    if 'error' in item:
                        raise RuntimeError(item['error'])
                    piece = item.get('message', {}).get('content', '')
                    whole += piece
                    buffer += piece
                    self.events.put(('piece', request_id, piece))
                    while True:
                        match = re.search(r'[.!?]+(?=\s)', buffer)
                        if not match:
                            break
                        end = match.end()
                        sentence = buffer[:end].strip()
                        buffer = buffer[end:].lstrip()
                        if sentence and not cancel_event.is_set():
                            self.speech.put((sentence, cancel_event))
            if cancel_event.is_set():
                return
            if buffer.strip():
                self.speech.put((buffer.strip(), cancel_event))
            self.events.put(('done', request_id, question, whole))
        except Exception as err:
            if not cancel_event.is_set():
                self.events.put(('error', request_id, str(err)))
        finally:
            with self.response_lock:
                if self.response_request_id == request_id:
                    self.active_http_response = None
                    self.response_request_id = None

    def speech_loop(self):
        while True:
            text, cancel_event = self.speech.get()
            try:
                if self.voice_on and (
                    cancel_event is None or not cancel_event.is_set()
                ):
                    say(text, cancel_event)
            except Exception as err:
                print('Spraakfout:', err)
            finally:
                self.speech.task_done()

    def read_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == 'spotify_browser':
                    if not webbrowser.open(event[1]):
                        self.spotify_message.configure(
                            text='Browser kon niet openen. Open de Pi-browser en probeer opnieuw.',
                            fg='#D5D5D5')
                elif event[0] == 'spotify_status':
                    self.spotify_message.configure(
                        text=event[1], fg=GREEN if event[2] else '#D5D5D5')
                elif event[0] == 'spotify_devices':
                    device_list = event[1]
                    self.spotify_device_ids = [None] + [
                        d.get('id') for d in device_list if d.get('id') and not d.get('is_restricted')
                    ]
                    names = ['Actief apparaat'] + [
                        d.get('name', 'Onbekend') + (' (actief)' if d.get('is_active') else '')
                        for d in device_list if d.get('id') and not d.get('is_restricted')
                    ]
                    self.spotify_device_box.configure(values=names)
                    self.spotify_device_box.current(0)
                    self.spotify_device_id = None
                    self.spotify_message.configure(
                        text=(str(len(names) - 1) + ' apparaten gevonden. Kies een apparaat.'
                              if len(names) > 1 else 'Geen apparaat. Open Spotify op telefoon of pc.'),
                        fg=GREEN if len(names) > 1 else MUTED)
                elif event[0] == 'spotify_action_done':
                    answer, chat_question, success = event[1:]
                    self.spotify_message.configure(
                        text=answer, fg=GREEN if success else '#D5D5D5')
                    if chat_question is not None:
                        # Muziekopdrachten worden wel zichtbaar in de geschiedenis,
                        # maar nooit naar het AI-model gestuurd.
                        self.append_message('Robot', answer)
                        try:
                            self.store_chat(chat_question, answer)
                        except OSError as err:
                            print('Muziekgeschiedenis niet opgeslagen:', err)
                elif event[0] == 'piece':
                    if event[1] == self.active_request_id and self.busy:
                        self.append_answer(event[2])
                elif event[0] == 'done':
                    if event[1] != self.active_request_id:
                        continue
                    # Laat het laatste stukje tekst in de ballon staan.
                    try:
                        self.store_chat(event[2], event[3])
                        self.status.configure(text='● Klaar voor je vraag', fg=GREEN)
                    except OSError as err:
                        self.status.configure(text='● Opslaan mislukt', fg='#D5D5D5')
                        print('Geheugenfout:', err)
                    self.busy = False
                    self.active_request_id = None
                    self.answer_label = None
                    self.answer_text = ''
                    self.draw_send_icon()
                    self.entry.focus_set()
                elif event[0] == 'error':
                    if event[1] != self.active_request_id:
                        continue
                    self.append_answer('\nFout: ' + event[2])
                    self.status.configure(text='● Verbindingsprobleem', fg='#D5D5D5')
                    self.busy = False
                    self.active_request_id = None
                    self.answer_label = None
                    self.answer_text = ''
                    self.draw_send_icon()
                    self.entry.focus_set()
        except queue.Empty:
            pass
        if not self._closed:
            self._events_job = self.root.after(50, self.read_events)

    def close(self):
        self._closed = True
        if self.cancel_event is not None:
            self.cancel_event.set()
        if self._events_job is not None:
            try:
                self.root.after_cancel(self._events_job)
            except tk.TclError:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == '__main__':
    RobotWindow().run()
