# Taskmaster — École 42

Projet développé en **Python** dans le cadre du cursus de l'école 42.

L'objectif est de développer un superviseur de processus UNIX inspiré de Supervisor, permettant de lancer, surveiller et contrôler plusieurs programmes depuis une interface interactive.

Ce projet aborde notamment la gestion des processus, les signaux UNIX, le multithreading, la synchronisation et la journalisation des événements.

## Fonctionnalités

- Lancement et supervision de plusieurs processus et instances.
- Gestion du cycle de vie et des états des processus.
- Politiques de redémarrage automatique configurables.
- Gestion des tentatives de redémarrage et des délais de démarrage.
- Arrêt gracieux et arrêt forcé après expiration d'un délai.
- Configuration des programmes depuis un fichier YAML.
- Rechargement dynamique de la configuration sans interruption des processus inchangés.
- Shell interactif avec les commandes `status`, `start`, `stop`, `restart`, `reload` et `exit`.
- Gestion des signaux UNIX.
- Redirection des flux standard et configuration de l'environnement des processus.
- Journalisation persistante des événements dans un fichier local.

## Architecture

Le superviseur repose sur une architecture modulaire, avec un thread de monitoring chargé de surveiller les processus pendant que l'utilisateur interagit avec le shell.

La synchronisation des opérations permet de protéger les données partagées entre le shell et le thread de monitoring.

Le projet est organisé autour de plusieurs fichiers :

- `config.py` : parsing et validation de la configuration YAML.
- `process.py` : création et gestion individuelle des processus.
- `supervisor.py` : supervision, politiques de redémarrage et rechargement de la configuration.
- `shell.py` : interface interactive de contrôle.
- `signal.py` : gestion des signaux UNIX.
- `logging_setup.py` : configuration du système de journalisation.
- `main.py` : orchestration générale du programme.
- `tests/` : 304 tests automatisés avec `unittest`.

## Utilisation

Le projet est développé et testé dans une machine virtuelle Debian 12 avec Vagrant et VirtualBox.

### Installation

```bash
vagrant up
vagrant ssh
cd /vagrant
source ~/.venvs/taskmaster/bin/activate
```

### Lancement

```bash
python -m src.main config/example.yaml
```

### Tests

```bash
python -m unittest discover -s tests -v
```

## Compétences mises en œuvre

- Programmation système en Python
- Gestion des processus et groupes de processus UNIX
- Gestion des signaux UNIX
- Multithreading et synchronisation
- Gestion des machines à états
- Parsing et validation de fichiers YAML
- Gestion des erreurs et des ressources système
- Journalisation des événements
- Tests unitaires et tests d'intégration
- Virtualisation avec Vagrant et VirtualBox

## Auteur

Charles-Louis Dutel — [GitHub](https://github.com/Charles-Louis-Dutel)