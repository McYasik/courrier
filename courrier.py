#!/usr/bin/env python3
"""Courrier : lire, chercher et ranger ses mails exportés (.eml), en local.

  python3 -I courrier.py serve  [--store DOSSIER] [--port 8765]
  python3 -I courrier.py import CHEMIN [--folder NOM] [--store DOSSIER]
  python3 -I courrier.py moi ADRESSE [ADRESSE...] [--store DOSSIER]
  python3 -I courrier.py demo DOSSIER

Lancer avec -I : les mails importés sont des données non fiables, et -I empêche Python de charger
quoi que ce soit depuis le dossier courant. Le dossier du programme est ajouté explicitement.
"""
import argparse
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from app import store as store_module  # noqa: E402

DEFAULT_STORE = os.environ.get('COURRIER_STORE') or str(pathlib.Path.home() / 'Documents' / 'Courrier')


def main():
    parser = argparse.ArgumentParser(description='Courrier, gestionnaire local de mails exportés.')
    sub = parser.add_subparsers(dest='command', required=True)

    serve = sub.add_parser('serve', help="lance l'interface sur http://127.0.0.1:PORT/")
    serve.add_argument('--store', default=DEFAULT_STORE)
    serve.add_argument('--port', type=int, default=8765)

    imp = sub.add_parser('import', help='importe un .eml, un zip ou un dossier (récursif)')
    imp.add_argument('path')
    imp.add_argument('--folder', help='dossier cible (sinon deviné depuis le nom des exports)')
    imp.add_argument('--store', default=DEFAULT_STORE)

    moi = sub.add_parser('moi', help='déclare vos adresses, pour reconnaître vos envois')
    moi.add_argument('addresses', nargs='+')
    moi.add_argument('--store', default=DEFAULT_STORE)

    demo = sub.add_parser('demo', help='crée un magasin de démonstration (mails fictifs)')
    demo.add_argument('store')

    args = parser.parse_args()

    if args.command == 'demo':
        from app import demo as demo_module
        demo_module.build(args.store)
        return

    store = store_module.Store(args.store)
    if args.command == 'serve':
        from app import server
        server.serve(store, args.port)
    elif args.command == 'import':
        folder_id = store.folder_for_name(args.folder) if args.folder else None
        counts = store.import_path(args.path, folder_id,
                                   lambda n, c: print(f'\r{n} lus, {c["added"]} ajoutés', end='', flush=True))
        print(f'\nAjoutés : {counts["added"]}, déjà présents : {counts["duplicate"]}, erreurs : {len(counts["errors"])}')
        for line in counts['errors'][:20]:
            print('  ' + line)
    elif args.command == 'moi':
        store.set_identities(args.addresses)
        print('Adresses enregistrées :', ', '.join(store.config['moi']))


if __name__ == '__main__':
    main()
