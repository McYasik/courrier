"""Serveur HTTP local : l'interface web et une API JSON sur le magasin.

Écoute sur 127.0.0.1 seulement. Protections, parce qu'un site ouvert dans le même navigateur peut
viser localhost : l'en-tête Host doit être le nôtre (contre le DNS rebinding), et toute écriture
exige un en-tête X-Courrier et un corps JSON, ce qu'une page tierce ne peut pas envoyer sans
pré-requête CORS, à laquelle on ne répond pas.
"""
import json
import mimetypes
import pathlib
import re
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB = pathlib.Path(__file__).resolve().parent.parent / 'web'
STATIC = {'/': 'index.html', '/app.css': 'app.css', '/app.js': 'app.js', '/favicon.svg': 'favicon.svg'}

BODY_CSP = ("default-src 'none'; img-src 'self' data:{remote}; style-src 'unsafe-inline'; font-src data:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
PAGE_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
BODY_FRAME = ('<!doctype html><html lang="fr"><head><meta charset="utf-8"><base target="_blank">'
              '<style>html{color-scheme:light}body{margin:0;padding:4px 2px;font:16px/1.55 system-ui,sans-serif;'
              'color:#1d1d1f;background:#fff;overflow-wrap:anywhere}img{max-width:100%;height:auto}'
              'table{max-width:100%}pre{white-space:pre-wrap}</style></head><body>{body}</body></html>')
# Types affichables dans le navigateur sans risque de script : le reste se télécharge.
VIEWABLE = re.compile(r'^(image/(png|jpe?g|gif|webp|bmp)|application/pdf|text/plain|text/csv)$')


class Job:
    """Import en tâche de fond : un seul à la fois, son avancement est interrogé par l'interface."""

    def __init__(self):
        self.state = {'running': False}
        self.lock = threading.Lock()

    def start(self, store, path, folder_id):
        with self.lock:
            if self.state.get('running'):
                raise ValueError('Un import est déjà en cours.')
            self.state = {'running': True, 'path': path, 'seen': 0, 'added': 0, 'duplicate': 0, 'errors': []}

        def progress(n, counts):
            self.state.update(seen=n, added=counts['added'], duplicate=counts['duplicate'], errors=counts['errors'][-20:])

        def run():
            try:
                counts = store.import_path(path, folder_id, progress)
                self.state.update(running=False, done=True, added=counts['added'], duplicate=counts['duplicate'],
                                  seen=counts['added'] + counts['duplicate'] + len(counts['errors']),
                                  errors=counts['errors'][-50:], error_count=len(counts['errors']))
            except Exception as error:
                self.state.update(running=False, done=True, failed=str(error))

        threading.Thread(target=run, daemon=True).start()


def make_handler(store, port):
    job = Job()
    hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}

    class Handler(BaseHTTPRequestHandler):
        server_version = 'Courrier'

        def log_message(self, fmt, *args):
            pass  # les URL contiennent des recherches : rien dans le terminal

        # --- Réponses ---------------------------------------------------------------------

        def send(self, status, body, ctype, headers=None):
            if isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'no-store')
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def json(self, data, status=200):
            self.send(status, json.dumps(data, ensure_ascii=False), 'application/json; charset=utf-8')

        def error(self, status, message):
            self.json({'error': message}, status)

        def file(self, name, mime, data, inline):
            """Pièce jointe ou .eml : en ligne seulement pour les types sans script, sinon téléchargement."""
            show = inline and VIEWABLE.match(mime or '')
            quoted = urllib.parse.quote(name, safe='')
            ascii_name = re.sub(r'[^A-Za-z0-9._ -]', '_', name) or 'fichier'
            disposition = 'inline' if show else 'attachment'
            ctype = (mime if show else 'application/octet-stream') or 'application/octet-stream'
            if show and ctype.startswith('text/'):
                ctype += '; charset=utf-8'
            headers = {'Content-Disposition': f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{quoted}'}
            if show and not ctype.startswith('application/pdf'):
                headers['Content-Security-Policy'] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
            self.send(200, data, ctype, headers)

        # --- Garde-fous -------------------------------------------------------------------

        def allowed(self):
            if self.headers.get('Host', '') not in hosts:
                self.error(403, 'Hôte refusé.')
                return False
            return True

        def payload(self):
            if self.headers.get('X-Courrier') != '1' or not self.headers.get('Content-Type', '').startswith('application/json'):
                raise PermissionError('Requête refusée.')
            origin = self.headers.get('Origin')
            if origin and urllib.parse.urlsplit(origin).netloc not in hosts:
                raise PermissionError('Origine refusée.')
            length = int(self.headers.get('Content-Length') or 0)
            return json.loads(self.rfile.read(length) or b'{}') if length else {}

        # --- Routage ----------------------------------------------------------------------

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self.allowed():
                return
            url = urllib.parse.urlsplit(self.path)
            query = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            try:
                self.route_get(url.path, query)
            except KeyError:
                self.error(404, 'Introuvable.')
            except (ValueError, PermissionError) as error:
                self.error(400, str(error))
            except Exception:
                traceback.print_exc()
                self.error(500, 'Erreur interne, voir le terminal.')

        def do_POST(self):
            if not self.allowed():
                return
            try:
                data = self.payload()
                self.route_post(urllib.parse.urlsplit(self.path).path, data)
            except KeyError:
                self.error(404, 'Introuvable.')
            except PermissionError as error:
                self.error(403, str(error))
            except (ValueError, FileNotFoundError) as error:
                self.error(400, str(error))
            except Exception:
                traceback.print_exc()
                self.error(500, 'Erreur interne, voir le terminal.')

        def route_get(self, path, q):
            if path in STATIC:
                name = STATIC[path]
                ctype = mimetypes.guess_type(name)[0] or 'text/plain'
                if ctype.startswith('text/') or ctype.endswith('javascript'):
                    ctype += '; charset=utf-8'
                headers = {'Content-Security-Policy': PAGE_CSP} if name == 'index.html' else {}
                self.send(200, (WEB / name).read_bytes(), ctype, headers)
                return
            filters = [f for f in (q.get('f') or '').split(',') if f]
            offset = max(0, int(q.get('offset') or 0))
            if path == '/api/state':
                self.json({'folders': store.folders(), 'stats': store.stats()})
            elif path == '/api/messages':
                lister = store.threads if q.get('grouped') == '1' else store.messages
                self.json(lister(q.get('folder'), q.get('q', ''), filters, q.get('sort', 'recent'), offset))
            elif m := re.fullmatch(r'/api/messages/(\d+)', path):
                self.json(store.message(int(m[1])))
            elif m := re.fullmatch(r'/api/messages/(\d+)/body', path):
                body, blocked = store.body_html(int(m[1]), q.get('remote') == '1')
                csp = BODY_CSP.format(remote=' https: http:' if q.get('remote') == '1' else '')
                self.send(200, BODY_FRAME.replace('{body}', body), 'text/html; charset=utf-8',
                          {'Content-Security-Policy': csp, 'X-Blocked-Images': str(blocked)})
            elif m := re.fullmatch(r'/api/messages/(\d+)/blocked', path):
                self.json({'blocked': store.body_html(int(m[1]))[1]})
            elif m := re.fullmatch(r'/api/messages/(\d+)/eml', path):
                item = store.message(int(m[1]))
                name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', (item['date'] or '')[:10] + ' ' + (item['subject'] or 'mail'))[:150]
                self.file(name.strip() + '.eml', 'message/rfc822', store.raw(int(m[1])), False)
            elif m := re.fullmatch(r'/api/threads/(\d+)', path):
                self.json(store.thread(int(m[1])))
            elif path == '/api/attachments':
                self.json(store.attachment_list(q.get('q', ''), q.get('kind', ''), q.get('inline') == '1',
                                                q.get('folder'), offset))
            elif m := re.fullmatch(r'/api/attachments/(\d+)', path):
                name, mime, data = store.attachment(int(m[1]))
                self.file(name, mime, data, q.get('inline') == '1')
            elif path == '/api/import/status':
                self.json(job.state)
            else:
                raise KeyError(path)

        def route_post(self, path, d):
            ids = lambda: store.resolve(d.get('ids', []), d.get('threads', []), d.get('scope'))
            if path == '/api/move':
                self.json({'before': store.move(ids(), int(d['folder']))})
            elif path == '/api/trash':
                self.json({'before': store.move(ids(), store.role_id('trash'))})
            elif path == '/api/archive':
                self.json({'before': store.move(ids(), store.role_id('archive'))})
            elif path == '/api/restore':
                self.json({'before': store.restore(ids())})
            elif path == '/api/place':
                store.place(d.get('items', []))
                self.json({'ok': True})
            elif path == '/api/star':
                store.star(ids(), bool(d.get('value')))
                self.json({'ok': True})
            elif path == '/api/trash/empty':
                # Sans cible : toute la corbeille. Avec cible : seulement ces mails, s'ils y sont.
                self.json(store.empty_trash(ids() if (d.get('ids') or d.get('threads')) else None))
            elif path == '/api/folders':
                self.json({'id': store.create_folder(d.get('name'), d.get('parent') or None)})
            elif m := re.fullmatch(r'/api/folders/(\d+)/rename', path):
                store.rename_folder(int(m[1]), d.get('name'))
                self.json({'ok': True})
            elif m := re.fullmatch(r'/api/folders/(\d+)/move', path):
                store.move_folder(int(m[1]), d.get('parent') or None)
                self.json({'ok': True})
            elif m := re.fullmatch(r'/api/folders/(\d+)/delete', path):
                self.json({'trashed': store.delete_folder(int(m[1]))})
            elif path == '/api/import':
                job.start(store, str(d.get('path') or '').strip(), d.get('folder') or None)
                self.json({'ok': True})
            elif path == '/api/identities':
                store.set_identities(d.get('addresses', []))
                self.json({'ok': True})
            else:
                raise KeyError(path)

    return Handler


def serve(store, port):
    server = ThreadingHTTPServer(('127.0.0.1', port), make_handler(store, port))
    print(f'Courrier : http://127.0.0.1:{port}/  (magasin : {store.root})  Ctrl+C pour arrêter.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
