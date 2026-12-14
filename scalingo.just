# SSH
ssh environment:
    scalingo run --app gsl-{{environment}} bash

# Run Django command
command environment command:
    scalingo run --app gsl-{{environment}} {{ if environment == "prod" { "--region osc-secnum-fr1" } else { "" } }} python manage.py {{command}}

# Login to Django shell
shell environment: (command environment "shell")

# Copy a database of a review app from parent
load-review-app environment pr_number:
    scalingo run --app gsl-{{environment}}-pr{{ pr_number }} "bash bin/copy_db.sh && python manage.py migrate"
