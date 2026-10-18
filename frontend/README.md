# Frontend

This project was generated using [Angular CLI](https://github.com/angular/angular-cli) version 19.2.13 and now uses Angular 22. See `../documentation/` for project-specific architecture and decisions.

## Development server

From the repository root, start the Docker development services:

```bash
docker compose up
```

Once the server is running, open your browser and navigate to `http://localhost:4200/`. The application will automatically reload whenever you modify any of the source files.

## Code scaffolding

Angular CLI includes powerful code scaffolding tools. To generate a new component, run:

```bash
ng generate component component-name
```

For a complete list of available schematics (such as `components`, `directives`, or `pipes`), run:

```bash
ng generate --help
```

## Building

Production builds run in the frontend Docker image. Check development compilation through the running service:

```bash
docker compose logs frontend
```

After dependency changes, install the lockfile in the frontend container with `docker compose exec -T frontend npm ci` and restart it with `docker compose restart frontend`.

## Running unit tests

From the repository root, execute unit tests with Angular’s Vitest runner and jsdom:

```bash
docker compose exec -T frontend npm test -- --watch=false
```

## Running end-to-end tests

For end-to-end (e2e) testing, run:

```bash
ng e2e
```

Angular CLI does not come with an end-to-end testing framework by default. You can choose one that suits your needs.

## Additional Resources

For more information on using the Angular CLI, including detailed command references, visit the [Angular CLI Overview and Command Reference](https://angular.dev/tools/cli) page.
