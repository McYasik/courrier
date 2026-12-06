"""Lecture d'un .eml : en-têtes, corps, pièces jointes, texte cité.

Les mails viennent d'expéditeurs inconnus : tout ce qui sort d'ici vers le navigateur est soit
du texte brut, soit du HTML reconstruit à partir d'une liste blanche (balises et attributs).
"""
import base64
import datetime
import email
import email.policy
import email.utils
import html
import re
from html.parser import HTMLParser


def parse(raw):
    """Analyse un .eml brut avec la politique moderne (en-têtes décodés, get_body)."""
    return email.message_from_bytes(raw, policy=email.policy.default)


def header(msg, name):
    """En-tête décodé, vide s'il est absent ou mal encodé."""
    try:
        return str(msg.get(name, '') or '').strip()
    except Exception:
        # En-tête non conforme (ex. Message-ID Microsoft entre crochets) : la valeur brute plutôt
        # que rien, sinon le dédoublonnage et les conversations perdent cet identifiant.
        for key, value in msg.raw_items():
            if key.lower() == name.lower():
                return re.sub(r'\s+', ' ', str(value)).strip()
        return ''


def addresses(msg, name):
    """Liste [[nom, adresse]] d'un en-tête d'adresses, adresses en minuscules."""
    try:
        values = msg.get_all(name, []) or []
        return [[n.strip(), a.strip().lower()] for n, a in email.utils.getaddresses([str(v) for v in values]) if a or n]
    except Exception:
        return []


def msgids(value):
    """Extrait les identifiants <...> d'un en-tête References ou In-Reply-To."""
    return re.findall(r'<[^<>\s]+>', value or '')


def thread_index_root(value):
    """Racine d'un Thread-Index Outlook : ses 22 premiers octets sont communs à toute la conversation."""
    try:
        data = base64.b64decode(re.sub(r'\s', '', value), validate=False)
        return data[:22].hex() if len(data) >= 22 else ''
    except Exception:
        return ''


def date_iso(msg):
    """Date du mail en ISO UTC, vide si illisible : le tri chronologique en dépend."""
    try:
        value = email.utils.parsedate_to_datetime(header(msg, 'Date'))
        if value.tzinfo is None:
            return value.strftime('%Y-%m-%dT%H:%M:%SZ')
        return value.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except Exception:
        return ''


# --- Parcours des parties -------------------------------------------------------------------

def leaves(part, path=()):
    """Parcourt les parties finales avec leur chemin. Un mail joint (message/rfc822) est une feuille :
    on ne descend pas dedans, il se télécharge entier."""
    if part.is_multipart() and part.get_content_type() != 'message/rfc822':
        for i, child in enumerate(part.iter_parts()):
            yield from leaves(child, path + (i,))
    else:
        yield path, part


def part_at(msg, path):
    """Retrouve la partie désignée par un chemin produit par leaves()."""
    part = msg
    for i in path:
        part = list(part.iter_parts())[i]
    return part


def body_parts(msg):
    """Parties HTML et texte retenues comme corps (None si absentes)."""
    try:
        htmlpart = msg.get_body(preferencelist=('html',))
    except Exception:
        htmlpart = None
    try:
        textpart = msg.get_body(preferencelist=('plain',))
    except Exception:
        textpart = None
    return htmlpart, textpart


def content(part):
    """Contenu décodé d'une partie : str pour du texte, bytes sinon. Tolère les charsets faux."""
    try:
        return part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b''
        if part.get_content_maintype() == 'text':
            return payload.decode('utf-8', 'replace')
        return payload


def part_bytes(part):
    """Octets d'une pièce jointe, prêts à télécharger."""
    if part.get_content_type() == 'message/rfc822':
        inner = part.get_payload()
        inner = inner[0] if isinstance(inner, list) and inner else inner
        try:
            return inner.as_bytes(policy=email.policy.default)
        except Exception:
            return bytes(str(inner), 'utf-8', 'replace')
    data = part.get_payload(decode=True)
    if data is None:
        value = content(part)
        data = value.encode('utf-8') if isinstance(value, str) else (value or b'')
    return data


def attachments(msg):
    """Pièces jointes : tout ce qui n'est pas le corps retenu. inline=1 pour les images de signature
    ou insérées dans le texte (Content-ID sans disposition attachment), masquées par défaut."""
    htmlpart, textpart = body_parts(msg)
    htmlsource = content(htmlpart) if htmlpart is not None else ''
    htmlsource = htmlsource if isinstance(htmlsource, str) else ''
    result = []
    for path, part in leaves(msg):
        if part is htmlpart or part is textpart:
            continue
        ctype = part.get_content_type()
        disposition = (part.get_content_disposition() or '').lower()
        name = part.get_filename() or ''
        if not name and ctype in ('text/plain', 'text/html') and disposition != 'attachment':
            continue  # partie alternative non retenue, pas un fichier
        cid = header(part, 'Content-ID').strip('<>')
        # Image insérée dans le texte : déclarée inline, ou appelée par cid: dans le HTML.
        inline = 1 if cid and (disposition != 'attachment' or f'cid:{cid}' in htmlsource) else 0
        if not name:
            ext = {'message/rfc822': '.eml', 'text/calendar': '.ics'}.get(ctype, '')
            name = ('mail-joint' if ctype == 'message/rfc822' else 'piece') + ext
        data = part_bytes(part)
        result.append({
            'part': '.'.join(map(str, path)), 'filename': safe_filename(name), 'mime': ctype,
            'size': len(data), 'cid': cid, 'inline': inline,
        })
    return result


def safe_filename(name):
    """Nom de fichier sans chemin ni caractère de contrôle, pour Content-Disposition."""
    name = re.sub(r'[\x00-\x1f\x7f/\\]', '_', str(name)).strip().strip('.') or 'piece'
    return name[:180]


# --- Texte ----------------------------------------------------------------------------------

class _TextExtractor(HTMLParser):
    """HTML vers texte lisible : sauts de ligne aux blocs, rien de style, script ni head."""
    BLOCKS = {'p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'blockquote', 'hr'}
    SKIP = {'style', 'script', 'head', 'title'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCKS:
            self.out.append('\n')
        if tag == 'hr':
            self.out.append('________________________________\n')
        # Repères de citation Outlook et Gmail : on les rend visibles pour split_quote().
        ident = dict(attrs).get('id', '') or ''
        klass = dict(attrs).get('class', '') or ''
        if ident in ('divRplyFwdMsg', 'appendonsend') or 'gmail_quote' in klass:
            self.out.append('\n\x00CITATION\x00\n')

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.out.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(source):
    parser = _TextExtractor()
    try:
        parser.feed(source)
        parser.close()
    except Exception:
        pass
    return tidy(''.join(parser.out))


def tidy(text):
    """Espaces normalisés, trois sauts de ligne au plus."""
    text = text.replace('\r\n', '\n').replace('\xa0', ' ')
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def body_text(msg):
    """Texte du corps : la partie texte si elle existe, sinon le HTML converti."""
    htmlpart, textpart = body_parts(msg)
    if textpart is not None:
        value = content(textpart)
        if isinstance(value, str) and value.strip():
            return tidy(value)
    if htmlpart is not None:
        value = content(htmlpart)
        if isinstance(value, str):
            return html_to_text(value)
    return ''


def body_text_for_reading(msg):
    """Texte destiné à la lecture en conversation : on préfère le HTML converti, qui porte les
    repères de citation d'Outlook, sinon la partie texte."""
    htmlpart, textpart = body_parts(msg)
    if htmlpart is not None:
        value = content(htmlpart)
        if isinstance(value, str) and value.strip():
            return html_to_text(value)
    return body_text(msg)


QUOTE_STARTS = [
    re.compile(r'^\x00CITATION\x00$'),
    re.compile(r'^_{10,}\s*$'),
    re.compile(r'^-{2,}\s*(Original Message|Message d.origine|Forwarded message|Message transféré)', re.I),
    re.compile(r'^(Le|On)\s.{4,200}(a écrit|wrote)\s*:\s*$', re.I),
    re.compile(r'^(De|From)\s*:\s.+$', re.I),
]


def split_quote(text):
    """Sépare le message neuf du texte cité (réponses et transferts). Rend (neuf, cité).
    Une ligne « De : » ne compte que si un « Envoyé : / Sent: / Date : » la suit de près, pour ne
    pas couper un message qui commence par « De : ma part… »."""
    lines = text.split('\n')
    for i, line in enumerate(lines):
        stripped = line.strip()
        for n, pattern in enumerate(QUOTE_STARTS):
            if not pattern.match(stripped):
                continue
            if n == 4:
                following = '\n'.join(lines[i + 1:i + 5])
                if not re.search(r'^(Envoyé|Sent|Date|Objet|Subject|À|To)\s*:', following, re.I | re.M):
                    continue
            new = '\n'.join(lines[:i]).strip()
            quoted = '\n'.join(l for l in lines[i:] if l.strip() != '\x00CITATION\x00').strip()
            if new:
                return new, quoted
    # Citation à la mode texte : bloc final de lignes commençant par « > ».
    cut = len(lines)
    while cut > 0 and (lines[cut - 1].startswith('>') or not lines[cut - 1].strip()):
        cut -= 1
    if cut < len(lines) and any(l.startswith('>') for l in lines[cut:]) and cut > 0:
        return '\n'.join(lines[:cut]).strip(), '\n'.join(lines[cut:]).strip()
    return text.replace('\x00CITATION\x00', '').strip(), ''


def snippet(text, size=180):
    """Aperçu d'une ligne : le début du message neuf."""
    new, _ = split_quote(text)
    return re.sub(r'\s+', ' ', new or text)[:size]


# --- HTML sûr -------------------------------------------------------------------------------

ALLOWED_TAGS = {
    'a', 'abbr', 'b', 'blockquote', 'br', 'caption', 'center', 'code', 'col', 'colgroup', 'dd', 'del',
    'div', 'dl', 'dt', 'em', 'font', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i', 'img', 'ins', 'li',
    'ol', 'p', 'pre', 's', 'small', 'span', 'strike', 'strong', 'sub', 'sup', 'table', 'tbody', 'td',
    'tfoot', 'th', 'thead', 'tr', 'u', 'ul', 'style',
}
VOID_TAGS = {'br', 'col', 'hr', 'img'}
ALLOWED_ATTRS = {
    'align', 'alt', 'bgcolor', 'border', 'cellpadding', 'cellspacing', 'class', 'color', 'colspan',
    'dir', 'face', 'height', 'href', 'id', 'lang', 'rowspan', 'size', 'span', 'src', 'style', 'title',
    'valign', 'width',
}
DROP_WITH_CONTENT = {'script', 'title', 'head', 'object', 'embed', 'iframe', 'frame', 'frameset',
                     'noscript', 'template', 'svg', 'math', 'form', 'select', 'textarea', 'button'}


class _Sanitizer(HTMLParser):
    """Reconstruit le HTML d'un mail avec une liste blanche. Les images cid: pointent vers l'API,
    les images distantes sont bloquées (pixels espions) sauf demande explicite."""

    def __init__(self, cid_url, remote):
        super().__init__(convert_charrefs=True)
        self.cid_url, self.remote = cid_url, remote
        self.out, self.drop, self.blocked = [], 0, 0
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        if tag in DROP_WITH_CONTENT:
            self.drop += 1
            return
        if self.drop or tag not in ALLOWED_TAGS:
            return
        if tag == 'style':
            self.in_style = True
            self.out.append('<style>')
            return
        kept = []
        for name, value in attrs:
            name = (name or '').lower()
            value = value or ''
            if name not in ALLOWED_ATTRS:
                continue
            if name == 'href':
                if not re.match(r'^(https?:|mailto:|#)', value.strip(), re.I):
                    continue
            if name == 'src':
                value = self.image_src(value.strip())
                if value is None:
                    continue
            if name == 'style':
                value = self.clean_css(value)
            kept.append(f' {name}="{html.escape(value, quote=True)}"')
        if tag == 'img' and not any(k.startswith(' src=') for k in kept):
            return  # image bloquée ou sans source : rien plutôt qu'une icône d'image cassée
        if tag == 'a':
            kept.append(' rel="noopener noreferrer" target="_blank"')
        self.out.append(f'<{tag}{"".join(kept)}>')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in DROP_WITH_CONTENT:
            self.drop = max(0, self.drop - 1)
            return
        if self.drop or tag not in ALLOWED_TAGS or tag in VOID_TAGS:
            return
        if tag == 'style':
            self.in_style = False
        self.out.append(f'</{tag}>')

    def handle_data(self, data):
        if self.drop:
            return
        if self.in_style:
            self.out.append(self.clean_css(data).replace('</', '<\\/'))
        else:
            self.out.append(html.escape(data, quote=False))

    def image_src(self, value):
        if value.lower().startswith('cid:'):
            return self.cid_url(value[4:])
        if value.lower().startswith('data:image/') and not value.lower().startswith('data:image/svg'):
            return value
        if re.match(r'^https?:', value, re.I):
            if self.remote:
                return value
            self.blocked += 1
            return None
        return None

    def clean_css(self, css):
        """Retire ce que le CSS sait faire de dangereux : expressions IE, imports, url() distantes
        (sauf si l'utilisateur a autorisé les images distantes, et jamais javascript:)."""
        css = re.sub(r'expression\s*\(|@import|behavior\s*:|-moz-binding|javascript:', '', css, flags=re.I)
        if not self.remote:
            def repl(m):
                self.blocked += 1
                return 'none'
            css = re.sub(r'url\s*\([^)]*\)', repl, css, flags=re.I)
        return css


def safe_html(source, cid_url, remote=False):
    """HTML sûr du corps et nombre d'images distantes bloquées."""
    sanitizer = _Sanitizer(cid_url, remote)
    try:
        sanitizer.feed(source)
        sanitizer.close()
    except Exception:
        pass
    return ''.join(sanitizer.out), sanitizer.blocked


def text_to_html(text):
    """Corps texte brut affiché en HTML : échappé, liens cliquables, retours à la ligne gardés."""
    escaped = html.escape(text)
    escaped = re.sub(r'(https?://[^\s<>&"]+)', r'<a href="\1" rel="noopener noreferrer" target="_blank">\1</a>', escaped)
    return f'<pre style="white-space:pre-wrap;font:inherit;margin:0">{escaped}</pre>'
