# Notes

A small service that stores notes.

- `GET /notes` lists notes
- `POST /notes` creates a note
- `GET /notes/{note_id}` and `DELETE /notes/{note_id}` read and delete a note
- `GET /health` tells whether the service runs

Set `DATABASE_URL` before starting.

## Run

    cp .env.example .env
    docker compose up -d --build
    docker compose exec backend alembic upgrade head

## Test

    cd backend && pytest

## Limitations

There is no sign-in. Run it only where everyone may see all notes.
