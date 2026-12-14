set dotenv-load

default:
    just --list

# Install Javascript dependencies
install-js:
    npm ci --ignore-scripts
    # For JS deps that distribute a bundle, just vendorize it
    while read jsfile; do cp "node_modules/$jsfile" "static/vendor/"; echo "Vendorized $jsfile"; done <vendorize.txt
    npm run build # to build tiptap bundle

run-celery:
    uv run celery --workdir src --app gsl worker --beat --loglevel INFO --scheduler django_celery_beat.schedulers:DatabaseScheduler

manage command:
    uv run python manage.py {{command}}


# Django shorthands
runserver: (manage "runserver")
migrate: (manage "migrate")
shell: (manage "shell")
makemigrations: (manage "makemigrations")
    uv run ruff format */migrations/*.py

migr app migration_number:
    uv run python manage.py migrate {{app}} {{migration_number}}

test path='':
    uv run pytest {{path}}

ruff-format:
    uv run ruff format

ruff-check:
    uv run ruff check

# Watch the repo and launch pytest on files save
test-watching folder_or_file:
    git ls-files | entr -c uv run pytest -vv {{folder_or_file}}


[private]
next-release-tag:
    #!/usr/bin/env bash
    set -euo pipefail
    git fetch --tags --quiet
    BASE_TAG="v$(date +%y.%m.%d)"
    if ! git tag --list | grep -qx "$BASE_TAG"; then
        echo "$BASE_TAG"
    else
        LAST=$(git tag --list "${BASE_TAG}.*" | sed "s/${BASE_TAG}\.//" | sort -n | tail -1)
        echo "${BASE_TAG}.$((${LAST:-0} + 1))"
    fi

# Create a release tag (vYY.MM.DD) and push it to trigger production deployment
release:
    #!/usr/bin/env bash
    set -euo pipefail
    TAG=$(just next-release-tag)
    echo "Creating and pushing tag: $TAG"
    git tag "$TAG"
    git push origin "$TAG"

# Preview the next release tag and the release notes GitHub will generate for it
release-notes:
    #!/usr/bin/env bash
    set -euo pipefail
    TAG=$(just next-release-tag)
    PREV=$(git tag --list 'v[0-9][0-9].[0-9][0-9].[0-9][0-9]*' --sort=-v:refname | head -1)
    SHA=$(git rev-parse HEAD)
    echo "Tag:           $TAG"
    echo "Previous tag:  ${PREV:-<none>}"
    echo "Target commit: $SHA ($(git log -1 --pretty=%s))"
    echo
    echo "----- Release notes (as GitHub would generate them) -----"
    PREV_ARGS=()
    if [ -n "$PREV" ]; then
        PREV_ARGS=(-f previous_tag_name="$PREV")
    fi
    gh api -X POST "repos/{owner}/{repo}/releases/generate-notes" \
        -f tag_name="$TAG" \
        "${PREV_ARGS[@]}" \
        -f target_commitish="$SHA" \
        --jq .body

# Scalingo: SSH
scalingo-django-ssh environment:
    scalingo run --app gsl-{{environment}} bash

# Scalingo: run Django command
scalingo-django-command environment command:
    scalingo run --app gsl-{{environment}} {{ if environment == "prod" { "--region osc-secnum-fr1" } else { "" } }} python manage.py {{command}}

# Scalingo: login to Django shell
scalingo-django-shell environment: (scalingo-django-command environment "shell")

# Scalingo: copy a database of a review app from parent
scalingo-load-review-app environment pr_number:
    scalingo run --app gsl-{{environment}}-pr{{ pr_number }} "bash bin/copy_db.sh && python manage.py migrate"

import? 'justfile.local'
