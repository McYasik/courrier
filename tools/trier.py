#!/usr/bin/env python3
"""Tri de la boîte de réception par grandes catégories.

  python3 -I tools/trier.py [--store DOSSIER]              essai à blanc : compte, ne déplace rien
  python3 -I tools/trier.py --appliquer [--store DOSSIER]  déplace et écrit tri_<date>.json
  python3 -I tools/trier.py --annuler tri_<date>.json      remet chaque mail où il était

Ne touche qu'aux mails de la boîte de réception. Les échanges humains y restent ; le courrier
automatique (RH, notifications, invitations) part dans des dossiers de catégorie. Les envois de
l'utilisateur rangés dans la réception rejoignent « Éléments envoyés ». Les règles sont évaluées
dans l'ordre, la première qui correspond l'emporte.
"""
import argparse
import collections
import datetime
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app import mail  # noqa: E402
from app.store import Store  # noqa: E402

DEFAULT_STORE = os.environ.get('COURRIER_STORE') or str(pathlib.Path.home() / 'Documents' / 'Courrier')

# (chemin du dossier, champ testé, motif). Champs : de (adresse + nom), objet, tout (de + objet).
REGLES = [
    ('Calendrier', 'calendrier', None),
    ('RH/Absences', 'tout', r'figgo|lucca|timmi|absences?\b|cong[ée]s|t[ée]l[ée]travail'),
    ('RH/Tickets restaurant', 'tout', r'edenred|ticket restaurant|swile'),
    ('RH/CSE et notes de service', 'objet', r'\bcse\b|[ée]lections? professionnelles?|note de service|information des salari[ée]s|consultation extraordinaire'),
    ('RH/Notes de frais et paie', 'objet', r'note de frais|notes de frais|bulletin de (paie|salaire)|\bpaie\b|salaire|mutuelle|pr[ée]voyance|attestation'),
    ('RH/Santé au travail', 'tout', r'ciamt|sant[ée] au travail|m[ée]decine du travail|visite m[ée]dicale'),
    ('Notifications/Comptes et sécurité', 'tout', r'mot de passe|password|reset your|security ?alert|securityalerts|code de (v[ée]rification|connexion)|verification code|your .{0,20}code is|connexion inhabituelle|sign-?in|msonlineservicesteam|accounts\.google'),
    ('Notifications/Moodle', 'de', r'moodle\.(org|com)|tracker\.moodle'),
    ('Notifications/Outils', 'de', r'zoho|github|gitlab|atlassian|jira|calendly|read\.ai|sharepoint|microsoft|office365|openai|anthropic|slack|notion|figma|google|teams|zoom|docusign|yousign|ovh|scaleway|sentry|matomo'),
    ('Notifications/Newsletters', 'liste', None),
    ('Notifications/Outils', 'de', r'no-?reply|notifications?@|mailer-daemon|postmaster|do-not-reply|ne-pas-repondre'),
]


def calendrier(msg_row, files):
    """Invitation, acceptation, refus : pièce text/calendar ou objet typique d'Outlook."""
    if any(f['mime'] == 'text/calendar' for f in files):
        return True
    return bool(re.match(r'(accept[ée]|refus[ée]|provisoire|invitation|annul[ée]|canceled|accepted|declined|tentative)\s*:', msg_row['subject'] or '', re.I))


def dossier(store, chemin):
    """Id du dossier « A/B », créé au besoin sous son parent."""
    parent = None
    for nom in chemin.split('/'):
        row = store.db.execute('SELECT id FROM folders WHERE name = ? AND parent_id IS ?', (nom, parent)).fetchone()
        parent = row['id'] if row else store.create_folder(nom, parent)
    return parent


def classer(store):
    """Destination proposée pour chaque mail de la réception : {id: chemin}."""
    inbox = store.role_id('inbox')
    plan = {}
    rows = store.db.execute('SELECT id, from_addr, from_name, subject, from_me FROM messages WHERE folder_id = ?', (inbox,)).fetchall()
    for row in rows:
        if row['from_me']:
            plan[row['id']] = 'Éléments envoyés'
            continue
        files = [dict(r) for r in store.db.execute('SELECT mime FROM attachments WHERE message_id = ?', (row['id'],))]
        champs = {'de': f"{row['from_addr']} {row['from_name']}", 'objet': row['subject'] or ''}
        champs['tout'] = champs['de'] + ' ' + champs['objet']
        for chemin, champ, motif in REGLES:
            if champ == 'calendrier':
                ok = calendrier(row, files)
            elif champ == 'liste':
                # Lettre d'information : en-tête List-Unsubscribe, lu dans le .eml.
                ok = bool(mail.header(mail.parse(store.raw(row['id'])), 'List-Unsubscribe'))
            else:
                ok = bool(re.search(motif, champs[champ], re.I))
            if ok:
                plan[row['id']] = chemin
                break
    return plan


def main():
    parser = argparse.ArgumentParser(description='Tri de la réception par grandes catégories.')
    parser.add_argument('--store', default=DEFAULT_STORE)
    parser.add_argument('--appliquer', action='store_true')
    parser.add_argument('--annuler', metavar='FICHIER')
    args = parser.parse_args()
    store = Store(args.store)

    if args.annuler:
        avant = json.loads(pathlib.Path(args.annuler).read_text(encoding='utf-8'))
        store.place(avant)
        print(f'{len(avant)} mails remis à leur place.')
        return

    plan = classer(store)
    compte = collections.Counter(plan.values())
    total = store.db.execute('SELECT COUNT(*) FROM messages WHERE folder_id = ?', (store.role_id('inbox'),)).fetchone()[0]
    for chemin, n in sorted(compte.items()):
        print(f'{n:5}  {chemin}')
    print(f'{total - len(plan):5}  restent dans la boîte de réception (échanges humains)')
    if not args.appliquer:
        print('\nEssai à blanc : rien n\'a bougé. Relancer avec --appliquer.')
        return

    # Emplacement d'avant, pour pouvoir tout annuler d'un coup.
    avant = store.placement(sorted(plan))
    trace = store.root / f'tri_{datetime.datetime.now():%Y-%m-%d_%H%M%S}.json'
    trace.write_text(json.dumps(avant), encoding='utf-8')
    for chemin in compte:
        cible = store.role_id('sent') if chemin == 'Éléments envoyés' else dossier(store, chemin)
        store.move([i for i, c in plan.items() if c == chemin], cible)
    print(f'\nAppliqué. Pour annuler : python3 -I tools/trier.py --annuler {trace}')


if __name__ == '__main__':
    main()
