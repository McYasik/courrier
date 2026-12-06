"""Magasin de démonstration : une quarantaine de mails fictifs, pour essayer l'outil et le tester
sans exposer de vrais mails. Conversations, citations Outlook, pièces jointes, image de signature,
newsletter avec images distantes."""
import datetime
import email.message
import email.utils
import pathlib
import random
import struct
import tempfile
import zlib

from . import store as store_module

MOI = ('Camille Martin', 'camille.martin@atelier-lumen.example')
PEOPLE = [
    ('Léa Bernard', 'lea.bernard@atelier-lumen.example'),
    ('Hugo Petit', 'hugo.petit@atelier-lumen.example'),
    ('Service RH', 'rh@atelier-lumen.example'),
    ('Nadia Roux', 'nadia.roux@client-orion.example'),
    ('Marc Dubois', 'marc.dubois@fournisseur-vega.example'),
]
NEWS = ('La Lettre du Numérique', 'noreply@lettre-numerique.example')


def png(color):
    """PNG 24×24 d'une couleur unie, sans dépendance."""
    raw = b''.join(b'\x00' + bytes(color) * 24 for _ in range(24))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 24, 24, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def pdf(title):
    """PDF minimal d'une page avec un titre."""
    text = title.encode('latin-1', 'replace')
    stream = b'BT /F1 18 Tf 72 720 Td (' + text + b') Tj ET'
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
               b'<< /Length ' + str(len(stream)).encode() + b' >>stream\n' + stream + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, offsets = b'%PDF-1.4\n', []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{i} 0 obj\n'.encode() + obj + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    out += f'trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode()
    return out


def address(person):
    return email.utils.formataddr(person)


def build_message(sender, to, subject, text, when, msgid, refs=(), quoted=None, files=(), signature=False, html_extra=''):
    """Mail au format Outlook : texte + HTML, citation dans un div#divRplyFwdMsg."""
    msg = email.message.EmailMessage()
    msg['From'] = address(sender)
    msg['To'] = ', '.join(address(p) for p in to)
    msg['Subject'] = subject
    msg['Date'] = email.utils.format_datetime(when)
    msg['Message-ID'] = msgid
    if refs:
        msg['In-Reply-To'] = refs[-1]
        msg['References'] = ' '.join(refs)
    plain = text + ('\n\n________________________________\n' + quoted if quoted else '')
    msg.set_content(plain)
    paragraphs = ''.join(f'<p>{line}</p>' for line in text.split('\n') if line)
    sig = '<p style="color:#555">— ' + sender[0] + '<br><img src="cid:logo@lumen" alt="Atelier Lumen" width="24" height="24"></p>' if signature else ''
    quote = ''
    if quoted:
        quote = ('<hr style="display:inline-block;width:98%"><div id="divRplyFwdMsg"><b>De :</b> ' + quoted.split('\n')[0]
                 + '</div><div>' + ''.join(f'<p>{l}</p>' for l in quoted.split('\n')[1:] if l) + '</div>')
    msg.add_alternative(f'<html><body><div style="font-family:Calibri,sans-serif">{paragraphs}{html_extra}{sig}</div>{quote}</body></html>', subtype='html')
    if signature:
        msg.get_payload()[1].add_related(png((200, 120, 40)), 'image', 'png', cid='<logo@lumen>', filename='image001.png', disposition='inline')
    for name, maintype, subtype, data in files:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


def build(target):
    """Écrit les mails fictifs puis les importe dans un magasin neuf."""
    random.seed(7)
    store = store_module.Store(target)
    store.set_identities([MOI[1]])
    start = datetime.datetime(2026, 9, 1, 9, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=2)))
    folders = {}
    counter = [0]

    def put(folder, msg):
        folders.setdefault(folder, []).append(msg)

    def mid():
        counter[0] += 1
        return f'<demo{counter[0]:04d}@atelier-lumen.example>'

    lea, hugo, rh, nadia, marc = PEOPLE
    # Conversation à quatre messages : note de frais, avec pièces jointes et correction.
    t = start
    a, b, c, d = mid(), mid(), mid(), mid()
    put('sent', build_message(MOI, [rh], 'Note de frais octobre', 'Bonjour,\nVoici ma note de frais d\'octobre avec les justificatifs.\nBonne journée,\nCamille',
                              t, a, files=[('note-de-frais-octobre.pdf', 'application', 'pdf', pdf('Note de frais octobre')),
                                           ('ticket-train.png', 'image', 'png', png((40, 90, 160)))]))
    put('inbox', build_message(rh, [MOI], 'RE: Note de frais octobre', 'Bonjour Camille,\nIl manque le justificatif du taxi du 12. Peux-tu le renvoyer ?\nMerci,\nLe service RH',
                               t + datetime.timedelta(days=1), b, refs=[a], signature=True,
                               quoted=f'{MOI[0]}\nEnvoyé : mardi\nVoici ma note de frais d\'octobre avec les justificatifs.'))
    put('sent', build_message(MOI, [rh], 'RE: Note de frais octobre', 'Le voici, désolée pour l\'oubli.\nCamille',
                              t + datetime.timedelta(days=1, hours=3), c, refs=[a, b],
                              files=[('recu-taxi-12.pdf', 'application', 'pdf', pdf('Recu taxi'))],
                              quoted=f'{rh[0]}\nEnvoyé : mercredi\nIl manque le justificatif du taxi du 12.'))
    put('inbox', build_message(rh, [MOI], 'RE: Note de frais octobre', 'Parfait, c\'est validé. Remboursement sur la paie de novembre.',
                               t + datetime.timedelta(days=2), d, refs=[a, b, c], signature=True,
                               quoted=f'{MOI[0]}\nEnvoyé : mercredi\nLe voici, désolée pour l\'oubli.'))

    # Projet client Orion : longue conversation, dans un dossier de projet.
    refs = []
    lines = [
        (nadia, 'Lancement du projet Orion', 'Bonjour,\nComme convenu, voici le cahier des charges du portail Orion.\nPouvez-vous nous faire un retour avant vendredi ?', [('cahier-des-charges-orion.pdf', 'application', 'pdf', pdf('Cahier des charges Orion'))]),
        (MOI, 'RE: Lancement du projet Orion', 'Bonjour Nadia,\nBien reçu, merci. Léa et Hugo regardent la partie technique.\nRetour jeudi.', []),
        (lea, 'RE: Lancement du projet Orion', 'J\'ai deux questions sur l\'authentification, je les note dans le tableau joint.', [('questions-orion.csv', 'text', 'csv', 'question;priorité\nSSO obligatoire ?;haute\nComptes invités ?;moyenne\n'.encode())]),
        (MOI, 'RE: Lancement du projet Orion', 'Nadia, voici nos questions en pièce jointe. Pouvons-nous en parler mardi à 10 h ?', [('questions-orion.csv', 'text', 'csv', 'question;priorité\nSSO obligatoire ?;haute\nComptes invités ?;moyenne\n'.encode())]),
        (nadia, 'RE: Lancement du projet Orion', 'Mardi 10 h, c\'est noté. Je vous envoie l\'invitation.', []),
        (hugo, 'RE: Lancement du projet Orion', 'Je prépare une maquette pour mardi.', [('maquette-accueil.png', 'image', 'png', png((30, 140, 110)))]),
    ]
    t = start + datetime.timedelta(days=5)
    for i, (who, subject, text, files) in enumerate(lines):
        m = mid()
        to = [nadia] if who is MOI else [MOI]
        previous = lines[i - 1] if i else None
        quoted = f'{previous[0][0]}\nEnvoyé : la veille\n{previous[2]}' if previous else None
        put('sent' if who is MOI else 'Projets/Orion', build_message(who, to, subject, text, t + datetime.timedelta(hours=7 * i), m,
                                                                      refs=list(refs), quoted=quoted, files=files, signature=(who is lea)))
        refs.append(m)

    # Fournisseur : devis et facture.
    t = start + datetime.timedelta(days=12)
    m1, m2 = mid(), mid()
    put('Fournisseurs', build_message(marc, [MOI], 'Devis écrans salle de réunion', 'Bonjour,\nVeuillez trouver notre devis pour les deux écrans.\nCordialement,\nMarc Dubois',
                                      t, m1, files=[('devis-2026-118.pdf', 'application', 'pdf', pdf('Devis 2026-118'))]))
    put('sent', build_message(MOI, [marc], 'RE: Devis écrans salle de réunion', 'Bonjour,\nDevis accepté, merci de nous envoyer la facture.\nCamille',
                              t + datetime.timedelta(days=1), m2, refs=[m1], quoted=f'{marc[0]}\nEnvoyé : lundi\nVeuillez trouver notre devis pour les deux écrans.'))
    put('Fournisseurs', build_message(marc, [MOI], 'Facture F-2026-0457', 'Bonjour,\nVoici la facture correspondant au devis 2026-118.',
                                      t + datetime.timedelta(days=9), mid(), refs=[m1, m2], files=[('facture-F-2026-0457.pdf', 'application', 'pdf', pdf('Facture F-2026-0457'))]))

    # Courrier courant : messages isolés, newsletters avec images distantes, RH.
    subjects = [
        (lea, 'Pot de départ de Hugo vendredi', 'Salut !\nOn organise un pot vendredi à 17 h en salle 2. Tu viens ?'),
        (rh, 'Campagne des entretiens annuels', 'Bonjour à toutes et à tous,\nLa campagne des entretiens annuels ouvre le 3 novembre. Le support est joint.'),
        (hugo, 'Accès au serveur de recette', 'Hello,\nTon compte sur le serveur de recette est créé. Identifiant envoyé à part.'),
        (rh, 'Tickets restaurant : nouvelle carte', 'Votre nouvelle carte arrive cette semaine par courrier interne.'),
        (lea, 'Relecture du rapport trimestriel', 'Tu peux relire la partie 3 avant jeudi ? Le fichier est joint.'),
        (nadia, 'Compte rendu réunion du 14', 'Bonjour,\nVoici le compte rendu de notre réunion.\nBonne journée.'),
    ]
    t = start + datetime.timedelta(days=20)
    for i, (who, subject, text) in enumerate(subjects):
        files = []
        if 'joint' in text:
            files = [(subject.split(' ')[0].lower() + '-support.pdf', 'application', 'pdf', pdf(subject))]
        if 'compte rendu' in subject.lower():
            files = [('compte-rendu-14.docx', 'application', 'vnd.openxmlformats-officedocument.wordprocessingml.document', b'PK\x03\x04demo')]
        put('inbox', build_message(who, [MOI], subject, text, t + datetime.timedelta(days=i * 2, hours=i), mid(), files=files, signature=(who is rh)))
    for i in range(4):
        extra = ('<p><img src="https://images.lettre-numerique.example/banniere.png" alt="Bannière" width="600"></p>'
                 '<p><a href="https://lettre-numerique.example/article">Lire l\'article</a></p>')
        put('inbox', build_message(NEWS, [MOI], f'La Lettre du Numérique n°{40 + i}', 'Au sommaire cette semaine : accessibilité, sobriété, et un dossier sur les formats ouverts.',
                                   start + datetime.timedelta(days=7 * i + 3), mid(), html_extra=extra))
    put('Archives', build_message(lea, [MOI], 'Photos du séminaire 2025', 'Les photos du séminaire, enfin !',
                                  start - datetime.timedelta(days=300), mid(), files=[(f'seminaire-{n}.png', 'image', 'png', png((90 + n * 30, 60, 120))) for n in range(3)]))

    with tempfile.TemporaryDirectory() as tmp:
        for folder, messages in folders.items():
            directory = pathlib.Path(tmp) / folder.split('/')[-1]
            directory.mkdir(parents=True, exist_ok=True)
            for n, msg in enumerate(messages):
                (directory / f'{n:03d}.eml').write_bytes(bytes(msg))
            if folder.startswith('Projets/'):
                target_id = store.create_folder(folder.split('/')[1], store.folder_for_name('Projets'))
            else:
                target_id = store.folder_for_name(folder)
            store.import_path(directory, target_id)
    print(f'Démo prête : {store.stats()["messages"]} mails dans {store.root}')
