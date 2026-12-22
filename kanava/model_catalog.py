"""Library model catalog. Jobs retain their evidence, while each new attempt resolves its role."""

from __future__ import annotations

import json
import subprocess
import tempfile
from typing import Literal, get_args

import httpx
from pydantic import Field, model_validator

from .contracts import (
    DEFAULT_MODELS,
    MODEL_PATTERNS,
    ExecutionProfile,
    GeminiReviewProfile,
    Model,
    ModelName,
    Offset,
    Reasoning,
    model_allowed,
)
from .errors import KanavaError, fail
from .storage import now

Slot = Literal["primary", "secondary", "tertiary"]
ROLES = {
    "segmentation": "Dividing into passages",
    "translation": "Translation",
    "correction": "Corrections and Auto-fix",
    "review": "Review",
    "final_edit": "Final edit",
    "annotation": "Note replies",
    "research": "Research",
}
# Roles that no longer exist. A stored catalogue, or a Settings window opened earlier, may still assign them.
RETIRED_ROLES = {"alignment"}


class Choice(Model):
    provider: Literal["codex", "gemini", "claude"]
    model: ModelName
    reasoning: Reasoning

    @property
    def key(self):
        return f"{self.provider}/{self.model}/{self.reasoning}"


PROVIDERS = {
    role: ["codex", "claude", "gemini"] if role == "review" else ["codex", "claude"] for role in ROLES
}


class Assignments(Model):
    slots: dict[Slot, str]
    roles: dict[str, Slot]
    custom: list[Choice] = Field(default_factory=list, max_length=500)

    @model_validator(mode="before")
    @classmethod
    def without_retired(cls, data):
        if isinstance(data, dict) and isinstance(data.get("roles"), dict):
            roles = {role: slot for role, slot in data["roles"].items() if role not in RETIRED_ROLES}
            return {**data, "roles": roles}
        return data

    @model_validator(mode="after")
    def complete(self):
        if set(self.slots) != set(DEFAULT_MODELS) or set(self.roles) != set(ROLES):
            raise ValueError("Assign all three slots and every role.")
        if len(set(self.slots.values())) != len(self.slots):
            raise ValueError("Choose a different model or effort for each slot.")
        if len({c.key for c in self.custom}) != len(self.custom):
            raise ValueError("Each custom model and effort must be unique.")
        return self


class SaveModels(Assignments):
    expected_version: Offset


class RefreshModels(Model):
    expected_version: Offset


class Catalog(Assignments):
    available: list[Choice]
    refreshed: dict[str, str] = Field(default_factory=dict)

    def choices(self):
        return {c.key: c for c in [*self.available, *self.custom]}

    def select(self, role):
        slot = self.roles[role]
        choice = self.choices().get(self.slots[slot])
        if choice is None or not model_allowed(choice.provider, choice.model):
            fail(
                "MODEL_UNAVAILABLE",
                f"The {slot} model is unavailable. Choose a replacement in Settings → Models.",
                409,
            )
        if choice.provider not in PROVIDERS[role]:
            fail("SCHEMA_INVALID", f"{ROLES[role]} requires a Codex or Claude slot.", 422)
        return choice

    def view(self, version, warnings=()):
        return {
            **self.model_dump(),
            "version": version,
            "warnings": list(warnings),
            "efforts": list(get_args(Reasoning)),
            "role_labels": ROLES,
            "providers": PROVIDERS,
            "model_patterns": MODEL_PATTERNS,
        }


def load(repo, db):
    data, version = repo.setting(db, "global", "model_catalog", None)
    defaults = {slot: Choice(**row) for slot, row in DEFAULT_MODELS.items()}
    if data is not None:
        catalog = Catalog.model_validate(data)
        catalog.available = [c for c in catalog.available if model_allowed(c.provider, c.model)]
        catalog.custom = [c for c in catalog.custom if model_allowed(c.provider, c.model)]
        # Older libraries have never discovered Claude. Offer the initial choice
        # until the first successful Claude refresh, without changing any role.
        if "claude" not in catalog.refreshed and not any(
            c.provider == "claude" for c in catalog.choices().values()
        ):
            catalog.available.extend(c for c in defaults.values() if c.provider == "claude")
        for slot, key in catalog.slots.items():
            parts = key.split("/")
            if len(parts) != 3 or not model_allowed(parts[0], parts[1]):
                # Do not silently send an existing role to another provider.
                catalog.slots[slot] = f"unavailable/{slot}"
        return catalog, version
    return Catalog(
        slots={s: c.key for s, c in defaults.items()},
        roles={r: "secondary" if r == "review" else "primary" for r in ROLES},
        available=list(defaults.values()),
    ), version


def save(repo, request):
    with repo.transaction() as db:
        catalog, version = load(repo, db)
        if version != request.expected_version:
            fail("REVISION_CONFLICT", "Models changed in another window. Reload Settings.", 409)
        catalog.slots, catalog.roles, catalog.custom = request.slots, request.roles, request.custom
        if any(not model_allowed(c.provider, c.model) for c in catalog.custom):
            fail("MODEL_UNAVAILABLE", "This model family is disabled in Kanava.")
        if any(key not in catalog.choices() for key in catalog.slots.values()):
            fail("MODEL_UNAVAILABLE", "Choose an available model for each slot.")
        for role in ROLES:
            catalog.select(role)
        version = repo.save_setting(
            db, "global", "model_catalog", catalog.model_dump(), request.expected_version
        )
    return catalog.view(version)


def resolve(repo, db, role, base=None, *, catalog=None):
    from .antigravity_review import uses_antigravity

    if catalog is None:
        catalog, _ = load(repo, db)
    choice = catalog.select(role)
    if base is None:
        settings, _ = repo.setting(db, "global", "execution", {})
        base = ExecutionProfile.from_retained(settings)
    selected = {"model": choice.model, "reasoning": choice.reasoning}
    if choice.provider == "claude":
        return base.model_copy(update={**selected, "transport": "claude", "executable": "claude"})
    if choice.provider == "codex":
        if base.transport == "claude":
            settings, _ = repo.setting(db, "global", "execution", {})
            selected.update(transport="cli", executable=settings.get("executable", "codex"))
        return base.model_copy(update=selected)
    transport = "antigravity" if uses_antigravity(repo) else "gemini"
    return GeminiReviewProfile.from_execution(base, transport).model_copy(update=selected)


def route(workspace, request, role, base, *, gemini_capacity):
    """Bind the selected profile to this request before launch, including resumed legacy work."""
    repo = workspace.repo
    with repo.transaction() as db:
        catalog, version = load(repo, db)
        profile = resolve(repo, db, role, base, catalog=catalog)
        if isinstance(profile, GeminiReviewProfile) != gemini_capacity:
            return None
        workspace.audit(
            db,
            request["request_id"],
            "execution.routed",
            {
                "role": role,
                "slot": catalog.roles[role],
                "catalog_version": version,
                "requested_ref": request["execution_profile_ref"],
                "profile_ref": repo.artifact(db, profile),
            },
        )
    return profile


def command(args, env):
    with tempfile.TemporaryDirectory(prefix="kanava-models-") as cwd:
        return subprocess.run(
            args, cwd=cwd, env=env, capture_output=True, text=True, timeout=30, check=True
        ).stdout


def codex_choices(profile):
    from .cli import Cli

    executable = Cli.executable(profile)
    if not executable:
        raise ValueError("Codex is unavailable")
    data = json.loads(command([executable, "debug", "models"], Cli.environment()))
    models = data["models"] if isinstance(data, dict) else data
    for model in models:
        if model.get("visibility") == "hide" or not model.get("context_window"):
            continue
        for level in model.get("supported_reasoning_levels", []):
            if level.get("effort") in get_args(Reasoning):
                yield Choice(provider="codex", model=model["slug"], reasoning=level["effort"])


def gemini_choices(workspace):
    from .antigravity_review import connection, uses_antigravity
    from .gemini_review import API_ROOT, GeminiReview

    if uses_antigravity(workspace.repo):
        executable, env = connection(workspace.repo)
        if not executable:
            raise ValueError("Antigravity is unavailable")
        for line in command([executable, "models"], env).splitlines():
            selector = line.split(maxsplit=1)[0] if line.strip() else ""
            name, _, effort = selector.rpartition("-")
            if name.startswith("gemini-") and effort in {"low", "medium", "high", "xhigh", "max"}:
                yield Choice(provider="gemini", model=name, reasoning=effort)
        return
    key = GeminiReview(workspace).key()
    if not key:
        raise ValueError("Gemini API key required")
    with httpx.Client(timeout=15, trust_env=False, headers={"x-goog-api-key": key}) as client:
        params = {"pageSize": 100}
        while True:
            page = client.get(f"{API_ROOT}/models", params=params).raise_for_status().json()
            for model in page["models"]:
                name = model["name"].removeprefix("models/")
                if name.startswith("gemini-") and "generateContent" in model.get(
                    "supportedGenerationMethods", []
                ):
                    yield Choice(
                        provider="gemini", model=name, reasoning=DEFAULT_MODELS["secondary"]["reasoning"]
                    )
            if not page.get("nextPageToken"):
                break
            params["pageToken"] = page["nextPageToken"]


def refresh(workspace, expected_version):
    from .claude import choices as claude_choices
    from .claude import connected

    repo = workspace.repo
    with repo.connection() as db:
        catalog, version = load(repo, db)
        if version != expected_version:
            fail("REVISION_CONFLICT", "Models changed in another window. Reload Settings.", 409)
        settings, _ = repo.setting(db, "global", "execution", {})
    profile = ExecutionProfile.from_retained(settings)
    if getattr(repo, "hosted_root", None) and profile.executable != "codex":
        fail("EXECUTION_FORBIDDEN", "Hosted execution uses the installed Codex CLI.", 403)
    previous_refresh = catalog.refreshed.copy()
    warnings = []
    sources = [("codex", codex_choices(profile)), ("gemini", gemini_choices(workspace))]
    if connected(repo):
        sources.append(("claude", claude_choices(repo)))
    for provider, choices in sources:
        try:
            found = {c.key: c for c in choices if model_allowed(c.provider, c.model)}
            if not found:
                raise ValueError("Empty provider catalog")
        except (
            OSError,
            subprocess.SubprocessError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
            KanavaError,
        ):
            warnings.append(f"Could not refresh {provider}. Previous entries retained.")
            continue
        catalog.available = [c for c in catalog.available if c.provider != provider] + list(found.values())
        catalog.refreshed[provider] = now()
    if catalog.refreshed != previous_refresh:
        with repo.transaction() as db:
            version = repo.save_setting(db, "global", "model_catalog", catalog.model_dump(), expected_version)
    return catalog.view(version, warnings)
