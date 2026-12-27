<!--
Sync Impact Report (temporary review material; remove before committing)

Version change: unversioned template → 1.0.0 (initial ratification)

Principles added (the template's five slots were expanded to eight):
- I. Clean Architecture
- II. Python Coding Standards
- III. Pydantic Models and Data Contracts
- IV. Repository Pattern and Data Access
- V. Angular Frontend Standards
- VI. Clean Code and SOLID
- VII. Testing Standards
- VIII. Security and Reliability

Sections added:
- Technology Stack
- Development Workflow (documentation standards, AI-assisted development)
- Governance (architectural decision priority, amendments, versioning, compliance)

Sections removed: none

Follow-up TODOs: none
-->

# Blinkut Constitution

These are mandatory project-wide engineering standards. They apply to all specifications,
implementation plans, code generation, code reviews, and refactoring.

## Core Principles

### I. Clean Architecture

The backend MUST separate concerns into these layers:

- **API/Presentation**: HTTP requests, responses, routing, and API-level concerns.
- **Application**: business use cases, orchestration, and application services.
- **Domain**: core business entities, domain rules, and business logic independent of
  infrastructure.
- **Infrastructure**: database access, external services, repository implementations, and
  third-party integrations.

Dependencies MUST point inward toward the domain and application layers. Business logic MUST
NOT depend directly on infrastructure implementations.

**Rationale**: Business rules stay testable and survive changes to frameworks and storage.

### II. Python Coding Standards

- Code MUST follow PEP 8 and Python best practices.
- Classes, methods, variables, and modules MUST have meaningful names.
- Functions MUST be small and focused.
- Type hints MUST be used consistently on parameters, return values, and variables.
- Explicit, readable implementations MUST be preferred over unnecessary abstractions.
- Duplicated code and unnecessary complexity MUST be avoided.
- Exception handling MUST be structured, with meaningful error messages.
- APIs MUST NOT expose internal exceptions, stack traces, or sensitive information.
- Asynchronous programming MUST be used where it gives a clear performance benefit, and
  SHOULD NOT be used otherwise.
- Global mutable state and tightly coupled components MUST be avoided.

### III. Pydantic Models and Data Contracts

- Pydantic v2 MUST be used for request validation, response serialization, and structured
  configuration.
- API requests and responses MUST have dedicated Pydantic models.
- Database models MUST NOT be used directly as API request or response contracts.
- Models MUST declare appropriate field constraints, validators, defaults, and optional types.
- Create, update, read, and internal operations MUST use separate models when their fields or
  rules differ.
- Validation errors MUST be handled consistently.
- Untyped dictionaries or generic objects MUST NOT be used where a structured model is
  appropriate.
- Model configuration and serialization rules MUST be explicit.

**Rationale**: Explicit contracts validate input at the boundary and keep persistence details
out of the public API.

### IV. Repository Pattern and Data Access

- Database operations MUST be abstracted behind repositories.
- Repository interfaces or protocols MUST be defined separately from their implementations.
- Queries and persistence logic MUST live inside repository implementations.
- Application services MUST depend on repository abstractions, not database implementations.
- Controllers and route handlers MUST NOT access the database directly.
- Repositories MUST handle persistence only and MUST NOT contain business logic.
- Repository implementations MUST be supplied through dependency injection, so they can be
  mocked or replaced in tests.
- Transactions MUST be used where needed to keep data consistent.

### V. Angular Frontend Standards

- The frontend MUST use Angular and TypeScript with strict type checking.
- Code MUST follow Angular's recommended project structure and coding conventions.
- Code MUST be organized with feature-based modules or standalone components.
- Components MUST focus on presentation and user interaction. Business logic MUST live in
  services, supplied through dependency injection.
- API contracts MUST use typed interfaces and models.
- API communication MUST be centralized in dedicated services.
- Reusable components and shared utilities SHOULD be used where appropriate.
- RxJS code MUST follow reactive programming principles and MUST avoid unnecessary
  subscriptions and memory leaks.
- Loading states, API errors, and empty states MUST be handled consistently.
- Complex forms MUST use reactive forms.
- Environment-specific configuration MUST stay outside business logic.

### VI. Clean Code and SOLID

All code MUST follow:

- The SOLID principles: Single Responsibility, Open/Closed, Liskov Substitution, Interface
  Segregation, and Dependency Inversion.
- DRY (Don't Repeat Yourself), KISS (Keep It Simple, Stupid), and YAGNI (You Aren't Gonna
  Need It).

Repository Pattern, Dependency Injection, and Service Layer are standard in this project.
Other design patterns MAY be used where appropriate.

Code MUST NOT contain:

- God classes or oversized functions.
- Deeply nested conditionals.
- Hardcoded configuration or secrets.
- Unnecessary abstractions or design patterns.
- Tight coupling between application layers.
- Duplicate business logic.
- Magic numbers or unexplained constants.

### VII. Testing Standards

- Business logic, services, and repositories MUST have unit tests.
- Database interactions and external dependencies MUST have integration tests.
- API request validation and response contracts MUST be tested.
- Application-level unit tests MUST mock infrastructure dependencies.
- Angular components and services MUST have tests.
- Tests MUST cover positive, negative, boundary, and failure scenarios.
- Tests MUST be deterministic and independent.
- A feature MUST NOT be considered complete without appropriate tests.

### VIII. Security and Reliability

- All external input MUST be validated.
- Credentials, API keys, and secrets MUST NOT be hardcoded.
- Sensitive configuration MUST be stored securely.
- Authentication and authorization MUST be applied where required.
- API error handling MUST be consistent.
- Logging MUST be structured and MUST NOT expose sensitive information.
- Code MUST follow secure coding practices and least privilege.
- External service failures MUST be handled gracefully.

## Technology Stack

- **Frontend**: Angular with TypeScript.
- **Backend**: Python.
- **Data validation**: Pydantic v2.
- **Architecture**: Clean Architecture with clear separation of concerns.
- **API communication**: RESTful APIs with well-defined request and response contracts.
- **Testing**: unit, integration, and API testing.

## Development Workflow

### Development and Documentation

- The folder structure MUST be clear and consistent, with meaningful file and directory names.
- Configuration MUST be kept separate from application logic.
- Architectural decisions and non-obvious business rules MUST be documented.
- Documentation MUST be updated when architecture or API contracts change.
- Implementations SHOULD be small, focused, and maintainable.
- A new dependency MUST have a clear justification.

### AI-Assisted Development

- The existing architecture and conventions MUST be understood before implementing a feature.
- Existing components, services, utilities, and abstractions MUST be reused where appropriate.
- A new architectural pattern MUST NOT be introduced without justification.
- Unrelated functionality MUST NOT be modified.
- Generated code MUST follow this constitution.
- Implementations MUST be reviewed for correctness, maintainability, security, and test
  coverage.
- Placeholder implementations, unnecessary TODOs, and incomplete functionality MUST NOT be
  left behind.

## Governance

This constitution governs all engineering work in this project.

### Architectural Decision Priority

Implementation decisions MUST be prioritized in this order:

1. Correctness and business requirements.
2. Maintainability and readability.
3. Separation of concerns and architectural consistency.
4. Security and reliability.
5. Testability.
6. Performance and scalability.
7. Simplicity and reduced operational complexity.

### Conflicts and Exceptions

When a principle conflicts with a specific requirement, the trade-off and its justification
MUST be documented. A principle MUST NOT be violated silently.

### Amendments and Versioning

An amendment MUST update this file, state what changed and why, and be reviewed before it is
merged. Versions follow semantic versioning:

- **MAJOR**: a principle or governance rule is removed or redefined incompatibly.
- **MINOR**: a principle or section is added, or guidance is materially expanded.
- **PATCH**: wording, typos, and other non-semantic clarifications.

### Compliance Review

Every implementation plan and code review MUST check compliance with this constitution and
MUST confirm that any exception is documented.

**Version**: 1.0.0 | **Ratified**: 2026-12-26 | **Last Amended**: 2026-12-26
