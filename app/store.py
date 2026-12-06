"""Magasin de mails : fichiers .eml immuables + index SQLite.

Le .eml importé n'est jamais modifié : il est rangé sous son empreinte sha256. Dossiers, suivi et
conversations sont des métadonnées de la base, ce qui rend chaque action réversible. Rien n'est
effacé du disque : vider la corbeille déplace les .eml dans ~/A_supprimer, que l'utilisateur vide
lui-même.
"""
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import threading
import unicodedata
import zipfile

from . import mail

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER REFERENCES folders(id),
    role TEXT UNIQUE, position INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, message_id TEXT, path TEXT NOT NULL,
    folder_id INTEGER NOT NULL REFERENCES folders(id), prev_folder_id INTEGER,
    thread_id INTEGER, date TEXT, from_name TEXT, from_addr TEXT, to_list TEXT, cc_list TEXT,
    subject TEXT, snippet TEXT, attach_count INTEGER DEFAULT 0, size INTEGER, from_me INTEGER DEFAULT 0,
    starred INTEGER DEFAULT 0, outlook_conv TEXT, thread_root TEXT, in_reply_to TEXT, refs TEXT,
    source TEXT, imported_at TEXT
);
CREATE INDEX IF NOT EXISTS messages_folder ON messages(folder_id, date);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread_id, date);
CREATE INDEX IF NOT EXISTS messages_msgid ON messages(message_id);
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    part TEXT, filename TEXT, mime TEXT, size INTEGER, cid TEXT, inline INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS attachments_message ON attachments(message_id);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    subject, people, body, files, tokenize="unicode61 remove_diacritics 2"
);
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY, at TEXT, source TEXT, added INTEGER, duplicates INTEGER, errors INTEGER
);
"""

# Dossiers spéciaux, créés à l'ouverture : l'interface s'appuie sur leur rôle, pas sur leur nom.
ROLES = [('inbox', 'Boîte de réception'), ('sent', 'Éléments envoyés'), ('archive', 'Archives'), ('trash', 'Corbeille')]

# Noms de dossiers d'export reconnus (sans accents, en minuscules) et rôle correspondant.
ROLE_ALIASES = {
    'reception': 'inbox', 'boite de reception': 'inbox', 'inbox': 'inbox',
    'envoye': 'sent', 'envoyes': 'sent', 'elements envoyes': 'sent', 'sent': 'sent', 'sent items': 'sent',
    'archive': 'archive', 'archives': 'archive',
}

PAGE = 100


def now():
    return datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def plain(value):
    """Minuscules sans accents, pour comparer des noms de dossiers."""
    value = unicodedata.normalize('NFKD', value or '')
    return ''.join(c for c in value if not unicodedata.combining(c)).lower().strip()


def fts_query(text):
    """Requête plein texte : chaque mot est cherché comme préfixe, tous les mots doivent y être.
    Les guillemets sont neutralisés : l'utilisateur ne peut pas casser la syntaxe FTS."""
    words = re.findall(r'[\w@.\-]+', text or '', re.UNICODE)
    return ' AND '.join('"' + w.replace('"', '') + '"*' for w in words if w.strip('.-'))


class Store:
    def __init__(self, root):
        self.root = pathlib.Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        (self.root / 'eml').mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / 'courrier.sqlite', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys = ON')
        self.db.execute('PRAGMA journal_mode = WAL')
        self.db.executescript(SCHEMA)
        for position, (role, name) in enumerate(ROLES):
            self.db.execute('INSERT OR IGNORE INTO folders(name, role, position) VALUES (?, ?, ?)', (name, role, position))
        self.db.commit()
        self.config = self.load_config()

    # --- Configuration ------------------------------------------------------------------------

    def load_config(self):
        """config.json du magasin : adresses de l'utilisateur, qui marquent ses envois (« Moi »)."""
        path = self.root / 'config.json'
        if not path.exists():
            path.write_text(json.dumps({'moi': []}, indent=2), encoding='utf-8')
        try:
            config = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            config = {}
        config['moi'] = [a.lower() for a in config.get('moi', [])]
        return config

    def role_id(self, role):
        return self.db.execute('SELECT id FROM folders WHERE role = ?', (role,)).fetchone()['id']

    # --- Import -------------------------------------------------------------------------------

    def folder_for_name(self, name):
        """Dossier cible d'un nom d'export : dossier spécial si le nom est reconnu, sinon un dossier
        du même nom à la racine, créé au besoin."""
        role = ROLE_ALIASES.get(plain(name))
        if role:
            return self.role_id(role)
        name = (name or '').strip() or 'Importés'
        row = self.db.execute('SELECT id FROM folders WHERE name = ? AND parent_id IS NULL', (name,)).fetchone()
        if row:
            return row['id']
        return self.db.execute('INSERT INTO folders(name, position) VALUES (?, 100)', (name,)).lastrowid

    def sources(self, path):
        """Énumère (nom de dossier deviné, libellé de source, octets, extra) pour un chemin d'import :
        un .eml, un zip d'export ou un dossier qui en contient, parcouru récursivement."""
        path = pathlib.Path(path).expanduser()
        if path.is_dir():
            for child in sorted(path.rglob('*')):
                if child.is_file() and child.suffix.lower() in ('.eml', '.zip'):
                    yield from self.sources_file(child)
        elif path.is_file():
            yield from self.sources_file(path)
        else:
            raise FileNotFoundError(str(path))

    def sources_file(self, path):
        if path.suffix.lower() == '.eml':
            yield path.parent.name, str(path), path.read_bytes(), {}
            return
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            return
        with archive:
            names = archive.namelist()
            if not any(n.lower().endswith('.eml') for n in names):
                return  # zip de pièces jointes : elles sont déjà dans les .eml
            manifest = {}
            if 'manifest.json' in names:
                try:
                    manifest = json.loads(archive.read('manifest.json'))
                except Exception:
                    manifest = {}
            records = {r.get('archivefile'): r for r in manifest.get('records', []) if isinstance(r, dict)}
            guess = manifest.get('folder') or re.split(r'_(v\d+_)?\d{6}-\d{6}', path.stem)[0] or path.parent.name
            for name in names:
                if name.lower().endswith('.eml') and not name.endswith('/'):
                    record = records.get(name, {})
                    yield guess, f'{path.name}:{name}', archive.read(name), {'conversation': record.get('conversation', '')}

    def add(self, raw, folder_id, source, extra=None):
        """Ajoute un .eml. Rend 'added' ou 'duplicate'. Le doublon se repère par Message-ID, à
        défaut par empreinte : le même mail exporté deux fois n'apparaît qu'une fois."""
        sha = hashlib.sha256(raw).hexdigest()
        msg = mail.parse(raw)
        message_id = mail.header(msg, 'Message-ID')
        if self.db.execute('SELECT 1 FROM messages WHERE sha256 = ?', (sha,)).fetchone():
            return 'duplicate'
        if message_id and self.db.execute('SELECT 1 FROM messages WHERE message_id = ?', (message_id,)).fetchone():
            return 'duplicate'
        relative = f'eml/{sha[:2]}/{sha}.eml'
        target = self.root / relative
        target.parent.mkdir(exist_ok=True)
        if not target.exists():
            target.write_bytes(raw)
            os.chmod(target, 0o600)
        sender = (mail.addresses(msg, 'From') or [['', '']])[0]
        to_list, cc_list = mail.addresses(msg, 'To'), mail.addresses(msg, 'Cc')
        text = mail.body_text(msg)
        files = mail.attachments(msg)
        real_files = [f for f in files if not f['inline']]
        subject = mail.header(msg, 'Subject')
        cursor = self.db.execute(
            '''INSERT INTO messages(sha256, message_id, path, folder_id, date, from_name, from_addr, to_list,
               cc_list, subject, snippet, attach_count, size, from_me, outlook_conv, thread_root, in_reply_to,
               refs, source, imported_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (sha, message_id, relative, folder_id, mail.date_iso(msg), sender[0], sender[1],
             json.dumps(to_list, ensure_ascii=False), json.dumps(cc_list, ensure_ascii=False), subject,
             mail.snippet(text), len(real_files), len(raw), int(sender[1] in self.config['moi']),
             (extra or {}).get('conversation', ''), mail.thread_index_root(mail.header(msg, 'Thread-Index')),
             ' '.join(mail.msgids(mail.header(msg, 'In-Reply-To'))), ' '.join(mail.msgids(mail.header(msg, 'References'))),
             source, now()))
        rowid = cursor.lastrowid
        self.db.executemany(
            'INSERT INTO attachments(message_id, part, filename, mime, size, cid, inline) VALUES (?,?,?,?,?,?,?)',
            [(rowid, f['part'], f['filename'], f['mime'], f['size'], f['cid'], f['inline']) for f in files])
        people = ' '.join(f'{n} {a}' for n, a in [sender] + to_list + cc_list)
        self.db.execute('INSERT INTO search(rowid, subject, people, body, files) VALUES (?,?,?,?,?)',
                        (rowid, subject, people, text, ' '.join(f['filename'] for f in real_files)))
        return 'added'

    def import_path(self, path, folder_id=None, progress=None):
        """Importe un chemin. folder_id force le dossier cible, sinon il est deviné par source.
        Une erreur sur un mail est notée et n'arrête pas l'import."""
        counts = {'added': 0, 'duplicate': 0, 'errors': []}
        with self.lock:
            for n, (guess, source, raw, extra) in enumerate(self.sources(path), 1):
                try:
                    target = folder_id or self.folder_for_name(guess)
                    counts['added' if self.add(raw, target, source, extra) == 'added' else 'duplicate'] += 1
                except Exception as error:
                    counts['errors'].append(f'{source} : {error}')
                if progress and n % 25 == 0:
                    self.db.commit()
                    progress(n, counts)
            self.rethread()
            self.db.execute('INSERT INTO imports(at, source, added, duplicates, errors) VALUES (?,?,?,?,?)',
                            (now(), str(path), counts['added'], counts['duplicate'], len(counts['errors'])))
            self.db.commit()
        return counts

    def rethread(self):
        """Recalcule les conversations par union de tous les liens connus entre mails : Message-ID,
        References, In-Reply-To, identifiant de conversation Outlook et racine du Thread-Index."""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        rows = self.db.execute('SELECT id, message_id, in_reply_to, refs, outlook_conv, thread_root FROM messages').fetchall()
        for row in rows:
            node = f'm{row["id"]}'
            keys = [f'id{row["message_id"]}'] if row['message_id'] else []
            keys += [f'id{k}' for k in (row['in_reply_to'] + ' ' + row['refs']).split()]
            if row['outlook_conv']:
                keys.append(f'oc{row["outlook_conv"]}')
            if row['thread_root']:
                keys.append(f'ti{row["thread_root"]}')
            for key in keys:
                union(node, key)
            find(node)
        # Numéro de conversation stable : le plus petit id de mail du groupe.
        groups = {}
        for row in rows:
            root = find(f'm{row["id"]}')
            groups[root] = min(groups.get(root, row['id']), row['id'])
        self.db.executemany('UPDATE messages SET thread_id = ? WHERE id = ?',
                            [(groups[find(f'm{row["id"]}')], row['id']) for row in rows])

    def set_identities(self, addresses):
        """Enregistre les adresses de l'utilisateur et recalcule « envoyé par moi »."""
        with self.lock:
            self.config['moi'] = sorted({a.strip().lower() for a in addresses if '@' in a})
            (self.root / 'config.json').write_text(json.dumps(self.config, indent=2, ensure_ascii=False), encoding='utf-8')
            self.db.execute('UPDATE messages SET from_me = 0')
            if self.config['moi']:
                marks = ','.join('?' * len(self.config['moi']))
                self.db.execute(f'UPDATE messages SET from_me = 1 WHERE from_addr IN ({marks})', self.config['moi'])
            self.db.commit()

    # --- Lecture ------------------------------------------------------------------------------

    def raw(self, message_id):
        row = self.db.execute('SELECT path FROM messages WHERE id = ?', (message_id,)).fetchone()
        if not row:
            raise KeyError(message_id)
        return (self.root / row['path']).read_bytes()

    def folders(self):
        """Dossiers avec leur nombre de mails et de mails suivis."""
        with self.lock:
            rows = self.db.execute('''SELECT f.id, f.name, f.parent_id, f.role, f.position,
                COUNT(m.id) AS total, COALESCE(SUM(m.starred), 0) AS starred
                FROM folders f LEFT JOIN messages m ON m.folder_id = f.id
                GROUP BY f.id ORDER BY f.position, f.name COLLATE NOCASE''').fetchall()
            return [dict(r) for r in rows]

    def summary(self, row):
        """Ligne de liste d'un mail, sans le corps."""
        item = dict(row)
        item['to_list'] = json.loads(item.get('to_list') or '[]')
        item['cc_list'] = json.loads(item.get('cc_list') or '[]')
        return item

    def where(self, folder, q, filters):
        """Clause WHERE commune aux listes. folder : id, 'all' (hors corbeille) ou 'starred'."""
        clauses, params = [], []
        trash = self.role_id('trash')
        if folder in (None, '', 'all'):
            clauses.append('m.folder_id != ?')
            params.append(trash)
        elif folder == 'starred':
            clauses.append('m.starred = 1 AND m.folder_id != ?')
            params.append(trash)
        else:
            clauses.append('m.folder_id = ?')
            params.append(int(folder))
        query = fts_query(q)
        if query:
            clauses.append('m.id IN (SELECT rowid FROM search WHERE search MATCH ?)')
            params.append(query)
        if 'pj' in filters:
            clauses.append('m.attach_count > 0')
        if 'moi' in filters:
            clauses.append('m.from_me = 1')
        if 'suivi' in filters:
            clauses.append('m.starred = 1')
        return ' AND '.join(clauses), params

    ORDERS = {'recent': 'm.date DESC', 'ancien': 'm.date ASC', 'expediteur': 'm.from_name COLLATE NOCASE, m.date DESC',
              'objet': 'm.subject COLLATE NOCASE, m.date DESC'}

    def messages(self, folder=None, q='', filters=(), sort='recent', offset=0, limit=PAGE):
        with self.lock:
            where, params = self.where(folder, q, filters)
            total = self.db.execute(f'SELECT COUNT(*) FROM messages m WHERE {where}', params).fetchone()[0]
            rows = self.db.execute(f'''SELECT m.*, f.name AS folder_name, f.role AS folder_role,
                (SELECT COUNT(*) FROM messages t WHERE t.thread_id = m.thread_id AND t.folder_id != ?) AS thread_count
                FROM messages m JOIN folders f ON f.id = m.folder_id WHERE {where}
                ORDER BY {self.ORDERS.get(sort, self.ORDERS["recent"])} LIMIT ? OFFSET ?''',
                [self.role_id('trash')] + params + [limit, offset]).fetchall()
            return {'total': total, 'items': [self.summary(r) for r in rows]}

    def threads(self, folder=None, q='', filters=(), sort='recent', offset=0, limit=PAGE):
        """Conversations ayant au moins un mail correspondant, avec le dernier de ces mails."""
        with self.lock:
            where, params = self.where(folder, q, filters)
            direction = 'ASC' if sort == 'ancien' else 'DESC'
            total = self.db.execute(f'SELECT COUNT(DISTINCT m.thread_id) FROM messages m WHERE {where}', params).fetchone()[0]
            groups = self.db.execute(f'''SELECT m.thread_id, COUNT(*) AS matching, MAX(m.date) AS last_date
                FROM messages m WHERE {where} GROUP BY m.thread_id ORDER BY last_date {direction} LIMIT ? OFFSET ?''',
                params + [limit, offset]).fetchall()
            trash = self.role_id('trash')
            items = []
            for group in groups:
                last = self.db.execute(f'''SELECT m.*, f.name AS folder_name, f.role AS folder_role FROM messages m
                    JOIN folders f ON f.id = m.folder_id WHERE m.thread_id = ? AND {where}
                    ORDER BY m.date DESC LIMIT 1''', [group['thread_id']] + params).fetchone()
                stats = self.db.execute('''SELECT COUNT(*) AS n, SUM(attach_count) AS files, MAX(starred) AS starred,
                    MIN(date) AS first_date, SUM(from_me) AS mine FROM messages WHERE thread_id = ? AND folder_id != ?''',
                    (group['thread_id'], trash)).fetchone()
                # Participants dans l'ordre d'apparition, l'utilisateur sous le nom « Moi ».
                people = []
                for p in self.db.execute('''SELECT CASE WHEN from_me THEN 'Moi' ELSE COALESCE(NULLIF(from_name, ''), from_addr) END AS who
                        FROM messages WHERE thread_id = ? AND folder_id != ? ORDER BY date''', (group['thread_id'], trash)):
                    if p['who'] and p['who'] not in people:
                        people.append(p['who'])
                item = self.summary(last)
                item.update({'thread_count': stats['n'] or group['matching'], 'matching': group['matching'],
                             'thread_files': stats['files'] or 0, 'thread_starred': stats['starred'] or 0,
                             'people': people, 'mine': stats['mine'] or 0,
                             'first_date': stats['first_date']})
                items.append(item)
            return {'total': total, 'items': items}

    def message(self, message_id, with_quote=False):
        """Fiche complète d'un mail : en-têtes, pièces jointes, texte (neuf et cité)."""
        with self.lock:
            row = self.db.execute('''SELECT m.*, f.name AS folder_name, f.role AS folder_role FROM messages m
                JOIN folders f ON f.id = m.folder_id WHERE m.id = ?''', (message_id,)).fetchone()
            if not row:
                raise KeyError(message_id)
            files = [dict(r) for r in self.db.execute(
                'SELECT id, filename, mime, size, inline FROM attachments WHERE message_id = ? ORDER BY id', (message_id,))]
        item = self.summary(row)
        msg = mail.parse(self.raw(message_id))
        htmlpart, _ = mail.body_parts(msg)
        text = mail.body_text_for_reading(msg)
        new, quoted = mail.split_quote(text)
        with self.lock:
            item['thread_count'] = self.db.execute('SELECT COUNT(*) FROM messages WHERE thread_id = ? AND folder_id != ?',
                                                   (row['thread_id'], self.role_id('trash'))).fetchone()[0]
        item.update({'attachments': files, 'has_html': htmlpart is not None, 'text': new, 'quoted': quoted,
                     'reply_to': mail.addresses(msg, 'Reply-To')})
        return item

    def thread(self, thread_id):
        """Tous les mails d'une conversation hors corbeille, du plus ancien au plus récent."""
        with self.lock:
            ids = [r['id'] for r in self.db.execute(
                'SELECT id FROM messages WHERE thread_id = ? AND folder_id != ? ORDER BY date',
                (thread_id, self.role_id('trash')))]
        return {'thread_id': thread_id, 'messages': [self.message(i) for i in ids]}

    def body_html(self, message_id, remote=False):
        """Corps HTML sûr d'un mail, et nombre d'images distantes bloquées."""
        msg = mail.parse(self.raw(message_id))
        htmlpart, textpart = mail.body_parts(msg)
        cids = {}
        with self.lock:
            for r in self.db.execute('SELECT id, cid FROM attachments WHERE message_id = ? AND cid != ""', (message_id,)):
                cids[r['cid']] = r['id']

        def cid_url(cid):
            ref = cids.get(cid.strip('<>'))
            return f'/api/attachments/{ref}?inline=1' if ref else None

        if htmlpart is not None:
            value = mail.content(htmlpart)
            if isinstance(value, str):
                return mail.safe_html(value, cid_url, remote)
        if textpart is not None:
            return mail.text_to_html(mail.content(textpart) or ''), 0
        return '', 0

    def attachment(self, attachment_id):
        """(nom, type, octets) d'une pièce jointe."""
        with self.lock:
            row = self.db.execute('SELECT * FROM attachments WHERE id = ?', (attachment_id,)).fetchone()
        if not row:
            raise KeyError(attachment_id)
        msg = mail.parse(self.raw(row['message_id']))
        path = tuple(int(i) for i in row['part'].split('.') if i != '')
        return row['filename'], row['mime'], mail.part_bytes(mail.part_at(msg, path))

    KINDS = {
        'pdf': "a.mime = 'application/pdf'",
        'image': "a.mime LIKE 'image/%'",
        'texte': "(a.mime LIKE '%word%' OR a.mime LIKE '%opendocument.text%' OR a.mime = 'text/plain' OR a.mime LIKE '%rtf%')",
        'tableur': "(a.mime LIKE '%sheet%' OR a.mime LIKE '%excel%' OR a.mime = 'text/csv')",
        'presentation': "(a.mime LIKE '%presentation%' OR a.mime LIKE '%powerpoint%')",
        'archive': "(a.mime LIKE '%zip%' OR a.mime LIKE '%compressed%' OR a.mime LIKE '%rar%')",
        'mail': "(a.mime = 'message/rfc822' OR a.mime = 'text/calendar')",
    }

    def attachment_list(self, q='', kind='', inline=False, folder=None, offset=0, limit=PAGE):
        """Toutes les pièces jointes, filtrables par nom, type et dossier. Les images de signature
        (inline) sont masquées sauf demande."""
        clauses, params = ['m.folder_id != ?'], [self.role_id('trash')]
        if folder not in (None, '', 'all'):
            clauses = ['m.folder_id = ?']
            params = [int(folder)]
        if not inline:
            clauses.append('a.inline = 0')
        if kind in self.KINDS:
            clauses.append(self.KINDS[kind])
        for word in re.findall(r'\S+', q or ''):
            clauses.append('(a.filename LIKE ? OR m.subject LIKE ? OR m.from_name LIKE ? OR m.from_addr LIKE ?)')
            params += [f'%{word}%'] * 4
        where = ' AND '.join(clauses)
        with self.lock:
            total = self.db.execute(f'SELECT COUNT(*) FROM attachments a JOIN messages m ON m.id = a.message_id WHERE {where}', params).fetchone()[0]
            rows = self.db.execute(f'''SELECT a.id, a.filename, a.mime, a.size, a.inline, m.id AS message_id,
                m.thread_id, m.subject, m.date, m.from_name, m.from_addr, m.from_me, f.name AS folder_name
                FROM attachments a JOIN messages m ON m.id = a.message_id JOIN folders f ON f.id = m.folder_id
                WHERE {where} ORDER BY m.date DESC, a.id LIMIT ? OFFSET ?''', params + [limit, offset]).fetchall()
        return {'total': total, 'items': [dict(r) for r in rows]}

    # --- Actions ------------------------------------------------------------------------------

    def resolve(self, ids=(), threads=(), scope=None):
        """Ids de mails visés : ceux donnés, plus les mails des conversations données. Avec un
        dossier de portée, une conversation ne compte que pour ses mails de ce dossier."""
        result = {int(i) for i in ids}
        for thread_id in threads:
            sql, params = 'SELECT id FROM messages WHERE thread_id = ?', [int(thread_id)]
            if scope not in (None, '', 'all', 'starred'):
                sql += ' AND folder_id = ?'
                params.append(int(scope))
            else:
                sql += ' AND folder_id != ?'
                params.append(self.role_id('trash'))
            result |= {r['id'] for r in self.db.execute(sql, params)}
        return sorted(result)

    def placement(self, ids):
        return [{'id': r['id'], 'folder': r['folder_id']} for r in self.db.execute(
            f'SELECT id, folder_id FROM messages WHERE id IN ({",".join("?" * len(ids))})', ids)] if ids else []

    def move(self, ids, folder_id):
        """Déplace des mails. Rend leur emplacement d'avant, qui sert à « Annuler »."""
        with self.lock:
            if not self.db.execute('SELECT 1 FROM folders WHERE id = ?', (folder_id,)).fetchone():
                raise KeyError(folder_id)
            before = self.placement(ids)
            trash = self.role_id('trash')
            for item in before:
                if item['folder'] == folder_id:
                    continue
                # Le dossier d'origine est retenu à l'entrée en corbeille, pour pouvoir restaurer.
                prev = item['folder'] if folder_id == trash else None
                self.db.execute('UPDATE messages SET folder_id = ?, prev_folder_id = COALESCE(?, prev_folder_id) WHERE id = ?',
                                (folder_id, prev, item['id']))
            self.db.commit()
            return before

    def place(self, items):
        """Remet chaque mail dans un dossier donné : c'est l'annulation d'un déplacement."""
        with self.lock:
            self.db.executemany('UPDATE messages SET folder_id = ? WHERE id = ?', [(int(i['folder']), int(i['id'])) for i in items])
            self.db.commit()

    def restore(self, ids):
        """Sort de la corbeille vers le dossier d'origine (la boîte de réception à défaut)."""
        with self.lock:
            before = self.placement(ids)
            inbox = self.role_id('inbox')
            self.db.executemany('UPDATE messages SET folder_id = COALESCE(prev_folder_id, ?), prev_folder_id = NULL WHERE id = ?',
                                [(inbox, i) for i in ids])
            self.db.commit()
            return before

    def star(self, ids, value):
        with self.lock:
            self.db.executemany('UPDATE messages SET starred = ? WHERE id = ?', [(1 if value else 0, i) for i in ids])
            self.db.commit()

    def empty_trash(self, ids=None):
        """Retire de la base les mails de la corbeille et déplace leurs .eml dans ~/A_supprimer.
        Rien n'est effacé du disque : c'est l'utilisateur qui vide ce dossier."""
        with self.lock:
            trash = self.role_id('trash')
            sql, params = 'SELECT id, path FROM messages WHERE folder_id = ?', [trash]
            if ids:
                sql += f' AND id IN ({",".join("?" * len(ids))})'
                params += list(ids)
            rows = self.db.execute(sql, params).fetchall()
            if not rows:
                return {'removed': 0, 'to': ''}
            target = pathlib.Path.home() / 'A_supprimer' / f'courrier_{datetime.datetime.now():%Y-%m-%d_%H%M%S}'
            target.mkdir(parents=True, exist_ok=True)
            for row in rows:
                source = self.root / row['path']
                if source.exists():
                    shutil.move(str(source), str(target / source.name))
                self.db.execute('DELETE FROM search WHERE rowid = ?', (row['id'],))
                self.db.execute('DELETE FROM attachments WHERE message_id = ?', (row['id'],))
                self.db.execute('DELETE FROM messages WHERE id = ?', (row['id'],))
            self.db.commit()
            return {'removed': len(rows), 'to': str(target)}

    # --- Dossiers -----------------------------------------------------------------------------

    def create_folder(self, name, parent_id=None):
        name = (name or '').strip()
        if not name:
            raise ValueError('Nom de dossier vide.')
        with self.lock:
            if parent_id and not self.db.execute('SELECT 1 FROM folders WHERE id = ?', (parent_id,)).fetchone():
                raise KeyError(parent_id)
            if self.db.execute('SELECT 1 FROM folders WHERE name = ? AND parent_id IS ?', (name, parent_id)).fetchone():
                raise ValueError(f'Le dossier « {name} » existe déjà à cet endroit.')
            folder_id = self.db.execute('INSERT INTO folders(name, parent_id, position) VALUES (?, ?, 100)',
                                        (name, parent_id)).lastrowid
            self.db.commit()
            return folder_id

    def rename_folder(self, folder_id, name):
        name = (name or '').strip()
        if not name:
            raise ValueError('Nom de dossier vide.')
        with self.lock:
            self.db.execute('UPDATE folders SET name = ? WHERE id = ?', (name, folder_id))
            self.db.commit()

    def move_folder(self, folder_id, parent_id):
        """Range un dossier dans un autre (ou à la racine). Refuse les boucles et les dossiers spéciaux."""
        with self.lock:
            row = self.db.execute('SELECT role FROM folders WHERE id = ?', (folder_id,)).fetchone()
            if not row or row['role']:
                raise ValueError('Les dossiers spéciaux restent à la racine.')
            node = parent_id
            while node:
                if node == folder_id:
                    raise ValueError('Un dossier ne peut pas aller dans un de ses sous-dossiers.')
                node = self.db.execute('SELECT parent_id FROM folders WHERE id = ?', (node,)).fetchone()['parent_id']
            self.db.execute('UPDATE folders SET parent_id = ? WHERE id = ?', (parent_id, folder_id))
            self.db.commit()

    def delete_folder(self, folder_id):
        """Supprime un dossier. Ses mails partent à la corbeille, ses sous-dossiers remontent d'un
        niveau : aucun mail n'est perdu."""
        with self.lock:
            row = self.db.execute('SELECT role, parent_id FROM folders WHERE id = ?', (folder_id,)).fetchone()
            if not row:
                raise KeyError(folder_id)
            if row['role']:
                raise ValueError('Les dossiers spéciaux ne se suppriment pas.')
            ids = [r['id'] for r in self.db.execute('SELECT id FROM messages WHERE folder_id = ?', (folder_id,))]
            self.db.execute('UPDATE messages SET folder_id = ?, prev_folder_id = NULL WHERE folder_id = ?',
                            (self.role_id('trash'), folder_id))
            self.db.execute('UPDATE folders SET parent_id = ? WHERE parent_id = ?', (row['parent_id'], folder_id))
            self.db.execute('DELETE FROM folders WHERE id = ?', (folder_id,))
            self.db.commit()
            return len(ids)

    def stats(self):
        with self.lock:
            row = self.db.execute('SELECT COUNT(*) AS n, COUNT(DISTINCT thread_id) AS threads, MIN(date) AS first, MAX(date) AS last FROM messages').fetchone()
            files = self.db.execute('SELECT COUNT(*) FROM attachments WHERE inline = 0').fetchone()[0]
            last = self.db.execute('SELECT * FROM imports ORDER BY id DESC LIMIT 1').fetchone()
        return {'messages': row['n'], 'threads': row['threads'], 'first': row['first'], 'last': row['last'],
                'files': files, 'last_import': dict(last) if last else None, 'moi': self.config['moi'],
                'root': str(self.root)}
