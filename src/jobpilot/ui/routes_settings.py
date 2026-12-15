"""Setup wizard, settings, CV upload, and email/AI connection test routes."""

from __future__ import annotations

import asyncio
import html
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import SecretStr, ValidationError

from jobpilot.context import AppContext
from jobpilot.core.config import Settings, WordPressBoardSettings
from jobpilot.core.errors import ProfileError
from jobpilot.core.models import JOB_LEVELS, JOB_TYPES, WorkType
from jobpilot.core.settings_store import (
    load_or_default_profile,
    masked_secrets_status,
    save_cv_pdf,
    save_profile,
    save_settings,
)
from jobpilot.matching.suggest import CvSuggestions
from jobpilot.ui.templating import render_template

router = APIRouter()

AVAILABLE_SITES: tuple[str, ...] = (
    "indeed",
    "google",
    "bayt",
    "linkedin",
    "glassdoor",
    "zip_recruiter",
)


def _optional_int(raw: str | None, label: str) -> int | None:
    """Blank means "not set"; anything else must be a whole number."""
    clean = (raw or "").strip().replace(",", "")
    if not clean:
        return None
    try:
        value = int(clean)
    except ValueError:
        raise ValueError(f"{label} must be a whole number.") from None
    if value < 0:
        raise ValueError(f"{label} cannot be negative.")
    return value


def default_cv_suggester(settings: Settings, profile_name: str) -> CvSuggestions:
    """Read the uploaded CVs (once; the result is cached) and suggest keywords and experience.

    The same cached result also feeds the job search and the relevance filter.
    """
    from jobpilot.infra.llm import LLMClient
    from jobpilot.matching.cvterms import load_cv_terms, merge_terms
    from jobpilot.matching.suggest import suggestions_from_terms

    profile = load_or_default_profile(profile_name, settings.profiles_dir)
    if not profile.resumes:
        raise ProfileError("Upload a CV first, then try again.")
    found = load_cv_terms(
        profile_name, settings.profiles_dir, profile, lambda: LLMClient(settings.llm)
    )
    return suggestions_from_terms(merge_terms(found))


CvSuggester = Callable[[Settings, str], CvSuggestions]


def _word_list(raw: str) -> list[str]:
    """Comma-separated words, trimmed, without blanks or repeats (ignoring case)."""
    seen: set[str] = set()
    words: list[str] = []
    for part in raw.split(","):
        word = part.strip()
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            words.append(word)
    return words


def _parse_keywords(raw: str) -> list[str]:
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or ["web developer"]


def _settings_context(
    request: Request,
    *,
    active_nav: str,
    saved_message: str = "",
    error_message: str = "",
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    profile = load_or_default_profile(profile_name, settings.profiles_dir)
    secrets_status = masked_secrets_status(settings)
    return {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": active_nav,
        "settings": settings,
        "profile": profile,
        "secrets_status": secrets_status,
        "available_sites": AVAILABLE_SITES,
        "level_options": [
            ("intern", "Intern / trainee"),
            ("junior", "Junior / entry"),
            ("mid", "Mid-level"),
            ("senior", "Senior / lead"),
        ],
        "type_options": [
            ("full_time", "Full-time"),
            ("part_time", "Part-time"),
            ("contract", "Contract"),
            ("internship", "Internship"),
        ],
        "work_types": [wt for wt in WorkType if wt != WorkType.UNKNOWN],
        "dry_run": settings.sending.dry_run,
        "daily_cap": settings.sending.daily_cap,
        "saved_message": saved_message,
        "error_message": error_message,
    }


def _apply_form_to_settings(
    current: Settings,
    *,
    keywords: str,
    country: str,
    work_type: str,
    posted_within_days: int,
    min_llm_score: int,
    sites: list[str],
    llm_base_url: str,
    llm_model: str,
    smtp_host: str,
    smtp_port: int,
    practice_mode: bool,
    daily_cap: int,
    require_review: bool,
    auto_approve_min_score: str,
    city: str | None = None,
    my_experience_years: str | None = None,
    min_salary_monthly: str | None = None,
    salary_currency: str | None = None,
    exclude_words: str | None = None,
    must_mention: str | None = None,
    job_levels: list[str] | None = None,
    job_types: list[str] | None = None,
    use_cv_keywords: bool | None = None,
    require_relevance: bool | None = None,
) -> Settings:
    updated = current.model_copy(deep=True)
    # None means the form did not include the field, so the saved value stays.
    if city is not None:
        updated.search.city = city.strip()
    if my_experience_years is not None:
        updated.search.my_experience_years = _optional_int(
            my_experience_years, "Years of experience"
        )
    if min_salary_monthly is not None:
        updated.search.min_salary_monthly = _optional_int(min_salary_monthly, "Minimum salary")
    if salary_currency is not None:
        updated.search.salary_currency = salary_currency.strip().upper()
    if use_cv_keywords is not None:
        updated.search.use_cv_keywords = use_cv_keywords
    if require_relevance is not None:
        updated.filters.require_relevance = require_relevance
    if exclude_words is not None:
        updated.filters.exclude_title_words = _word_list(exclude_words)
    if must_mention is not None:
        updated.filters.must_mention_words = _word_list(must_mention)
    if job_levels is not None:
        updated.search.job_levels = [x for x in JOB_LEVELS if x in job_levels]  # type: ignore[misc]
    if job_types is not None:
        updated.search.job_types = [x for x in JOB_TYPES if x in job_types]  # type: ignore[misc]
    updated.search.keywords = _parse_keywords(keywords)
    clean_country = country.strip()
    updated.search.country = (
        None if clean_country.casefold() in {"", "worldwide", "all", "none"} else clean_country
    )
    updated.search.work_type = WorkType(work_type)
    updated.search.posted_within_days = posted_within_days
    updated.matching.min_llm_score = min_llm_score
    updated.sources.jobspy.sites = (
        sites if (sites or updated.sources.wordpress or updated.sources.html) else ["indeed"]
    )
    updated.llm.base_url = llm_base_url.strip() or current.llm.base_url
    updated.llm.model = llm_model.strip() or current.llm.model
    updated.smtp.host = smtp_host.strip() or current.smtp.host
    updated.smtp.port = smtp_port
    updated.sending.dry_run = practice_mode
    updated.sending.daily_cap = daily_cap
    updated.sending.require_review = require_review
    clean_auto = auto_approve_min_score.strip()
    updated.sending.auto_approve_min_score = int(clean_auto) if clean_auto else None
    return Settings.model_validate(updated.model_dump())


async def _read_cv_after_upload(request: Request, settings: Settings, profile_name: str) -> str:
    """Read the new CV with the AI so searching can start from it. Never fails the upload.

    Skipped when no AI key is saved yet; the first search then reads the CV instead.
    """
    if settings.llm.api_key is None or not settings.llm.api_key.get_secret_value().strip():
        return "Add your AI key in Settings so jobpilot can read it and suggest searches."
    suggester: CvSuggester = request.app.state.cv_suggester
    try:
        found = await asyncio.to_thread(suggester, settings, profile_name)
    except Exception as exc:  # the CV is saved either way
        return f"Saved, but reading it failed: {exc}"
    if found.keywords:
        return "Read your CV. Searches will include: " + ", ".join(found.keywords[:4]) + "."
    return "Read your CV, but found no job titles in it."


@router.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request) -> HTMLResponse:
    """Render the first-run setup wizard."""
    return render_template(request, "setup.html", _settings_context(request, active_nav="setup"))


@router.post("/setup", response_model=None)
async def setup_save(
    request: Request,
    name: str = Form(...),
    signature: str = Form(""),
    smtp_user: str = Form(""),
    smtp_app_password: str = Form(""),
    llm_base_url: str = Form("https://generativelanguage.googleapis.com/v1beta/openai/"),
    llm_model: str = Form("gemini-2.5-flash"),
    llm_api_key: str = Form(""),
    country: str = Form("worldwide"),
    keywords: str = Form("web developer, digital marketing"),
    work_type: str = Form("any"),
    posted_within_days: int = Form(7),
    min_llm_score: int = Form(70),
    sites: list[str] = Form(default=[]),  # noqa: B008
    cv_variant: str = Form("default"),
    cv_file: UploadFile | None = File(None),  # noqa: B008
) -> HTMLResponse | RedirectResponse:
    """Save initial setup wizard configuration and redirect to the dashboard."""
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    config_path: Path = request.app.state.config_path
    env_path: Path = request.app.state.env_path

    try:
        updated_settings = _apply_form_to_settings(
            settings,
            keywords=keywords,
            country=country,
            work_type=work_type,
            posted_within_days=posted_within_days,
            min_llm_score=min_llm_score,
            sites=sites,
            llm_base_url=llm_base_url,
            llm_model=llm_model,
            smtp_host=settings.smtp.host,
            smtp_port=settings.smtp.port,
            practice_mode=True,
            daily_cap=settings.sending.daily_cap,
            require_review=True,
            auto_approve_min_score="",
        )
        saved = save_settings(
            updated_settings,
            config_path=config_path,
            env_path=env_path,
            llm_api_key=llm_api_key or None,
            smtp_user=smtp_user or None,
            smtp_app_password=smtp_app_password or None,
        )

        profile = load_or_default_profile(profile_name, saved.profiles_dir)
        profile.name = name.strip() or "Your Name"
        profile.email = smtp_user.strip() or profile.email
        profile.signature = signature.strip() or f"Best regards,\n{profile.name}"

        if cv_file is not None and cv_file.filename:
            raw = await cv_file.read()
            if raw:
                safe_var, rel_path = save_cv_pdf(
                    profile_name=profile_name,
                    profiles_dir=saved.profiles_dir,
                    variant=cv_variant,
                    filename=cv_file.filename,
                    data=raw,
                    resumes=profile.resumes,
                )
                profile.resumes[safe_var] = rel_path

        save_profile(profile, profile_name=profile_name, profiles_dir=saved.profiles_dir)
        AppContext(saved).repo.ping()
    except (ValueError, ValidationError) as exc:
        ctx = _settings_context(request, active_nav="setup", error_message=str(exc))
        return render_template(request, "setup.html", ctx)

    return RedirectResponse(url="/", status_code=303)


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request) -> HTMLResponse:
    """Render the settings page with secrets masked."""
    return render_template(
        request, "settings.html", _settings_context(request, active_nav="settings")
    )


@router.post("/settings", response_class=HTMLResponse)
async def settings_save(
    request: Request,
    name: str = Form(...),
    email: str = Form(""),
    phone: str = Form(""),
    linkedin: str = Form(""),
    signature: str = Form(""),
    smtp_host: str = Form("smtp.gmail.com"),
    smtp_port: int = Form(465),
    smtp_user: str = Form(""),
    smtp_app_password: str = Form(""),
    llm_base_url: str = Form("https://generativelanguage.googleapis.com/v1beta/openai/"),
    llm_model: str = Form("gemini-2.5-flash"),
    llm_api_key: str = Form(""),
    country: str = Form(""),
    keywords: str = Form("web developer"),
    work_type: str = Form("any"),
    posted_within_days: int = Form(7),
    min_llm_score: int = Form(70),
    sites: list[str] = Form(default=[]),  # noqa: B008
    practice_mode: str = Form("off"),
    daily_cap: int = Form(15),
    require_review: str = Form("off"),
    auto_approve_min_score: str = Form(""),
    city: str = Form(""),
    my_experience_years: str = Form(""),
    min_salary_monthly: str = Form(""),
    salary_currency: str = Form(""),
    exclude_words: str = Form(""),
    must_mention: str = Form(""),
    use_cv_keywords: str = Form("off"),
    require_relevance: str = Form("off"),
    job_levels: list[str] = Form(default=[]),  # noqa: B008
    job_types: list[str] = Form(default=[]),  # noqa: B008
) -> HTMLResponse:
    """Validate and save settings to config.yaml, profile.yaml, and .env (secrets)."""
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    config_path: Path = request.app.state.config_path
    env_path: Path = request.app.state.env_path

    try:
        updated_settings = _apply_form_to_settings(
            settings,
            keywords=keywords,
            country=country,
            work_type=work_type,
            posted_within_days=posted_within_days,
            min_llm_score=min_llm_score,
            sites=sites,
            llm_base_url=llm_base_url,
            llm_model=llm_model,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            practice_mode=(practice_mode == "on"),
            daily_cap=daily_cap,
            require_review=(require_review == "on"),
            auto_approve_min_score=auto_approve_min_score,
            city=city,
            my_experience_years=my_experience_years,
            min_salary_monthly=min_salary_monthly,
            salary_currency=salary_currency,
            exclude_words=exclude_words,
            must_mention=must_mention,
            job_levels=job_levels,
            job_types=job_types,
            use_cv_keywords=(use_cv_keywords == "on"),
            require_relevance=(require_relevance == "on"),
        )
        saved = save_settings(
            updated_settings,
            config_path=config_path,
            env_path=env_path,
            llm_api_key=llm_api_key or None,
            smtp_user=smtp_user or None,
            smtp_app_password=smtp_app_password or None,
        )
        profile = load_or_default_profile(profile_name, saved.profiles_dir)
        profile.name = name.strip() or profile.name or "Your Name"
        profile.email = email.strip()
        profile.phone = phone.strip()
        profile.linkedin = linkedin.strip()
        profile.signature = signature.strip()
        save_profile(profile, profile_name=profile_name, profiles_dir=saved.profiles_dir)
    except (ValueError, ValidationError) as exc:
        ctx = _settings_context(request, active_nav="settings", error_message=str(exc))
        return render_template(request, "settings.html", ctx)

    ctx = _settings_context(
        request,
        active_nav="settings",
        saved_message="Settings saved. Secrets were written only to .env.",
    )
    return render_template(request, "settings.html", ctx)


@router.post("/settings/cv", response_class=HTMLResponse)
async def upload_cv(
    request: Request,
    variant: str = Form("default"),
    file: UploadFile = File(...),  # noqa: B008
) -> HTMLResponse:
    """Upload a PDF CV for a named variant and update profile.yaml."""
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    raw = await file.read()

    try:
        profile = load_or_default_profile(profile_name, settings.profiles_dir)
        safe_var, rel_path = save_cv_pdf(
            profile_name=profile_name,
            profiles_dir=settings.profiles_dir,
            variant=variant,
            filename=file.filename or "",
            data=raw,
            resumes=profile.resumes,
        )
        if not profile.name:
            profile.name = "Your Name"
        profile.resumes[safe_var] = rel_path
        save_profile(profile, profile_name=profile_name, profiles_dir=settings.profiles_dir)
        cv_note = await _read_cv_after_upload(request, settings, profile_name)
    except ValueError as exc:
        profile = load_or_default_profile(profile_name, settings.profiles_dir)
        return render_template(
            request,
            "partials/cv_list.html",
            {
                "request": request,
                "profile": profile,
                "cv_error": str(exc),
                "cv_message": "",
            },
            status_code=400,
        )

    return render_template(
        request,
        "partials/cv_list.html",
        {
            "request": request,
            "profile": profile,
            "cv_error": "",
            "cv_message": f"Uploaded CV '{safe_var}' ({rel_path.name}). {cv_note}".strip(),
        },
    )


@router.post("/settings/cv/{variant}/delete", response_class=HTMLResponse)
async def delete_cv(request: Request, variant: str) -> HTMLResponse:
    """Remove a CV variant from profile.yaml and delete its file if present."""
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    profile = load_or_default_profile(profile_name, settings.profiles_dir)

    rel_path = profile.resumes.pop(variant, None)
    if rel_path is not None:
        save_profile(profile, profile_name=profile_name, profiles_dir=settings.profiles_dir)
        pdf_path = (settings.profiles_dir / profile_name / rel_path).resolve()
        profile_dir = (settings.profiles_dir / profile_name).resolve()
        if pdf_path.parent == profile_dir and pdf_path.is_file():
            pdf_path.unlink()

    return render_template(
        request,
        "partials/cv_list.html",
        {
            "request": request,
            "profile": profile,
            "cv_error": "",
            "cv_message": f"Removed CV '{variant}'." if rel_path else "",
        },
    )


@router.post("/settings/suggest-keywords", response_class=HTMLResponse)
async def suggest_keywords(
    request: Request,
    llm_base_url: str = Form(""),
    llm_api_key: str = Form(""),
) -> HTMLResponse:
    """Suggest search keywords and years of experience from the uploaded CV (uses the AI key).

    An AI address or key typed on the page (not saved yet) is used for this request only.
    """
    settings: Settings = request.app.state.settings_loader()
    if llm_base_url.strip() or llm_api_key.strip():
        settings = settings.model_copy(deep=True)
        if llm_base_url.strip():
            settings.llm.base_url = llm_base_url.strip()
        if llm_api_key.strip():
            settings.llm.api_key = SecretStr(llm_api_key.strip())
    profile_name: str = request.app.state.profile_name
    suggester: CvSuggester = request.app.state.cv_suggester
    context: dict[str, Any] = {"request": request, "suggestions": None, "suggest_error": ""}
    try:
        context["suggestions"] = await asyncio.to_thread(suggester, settings, profile_name)
    except ProfileError as exc:
        context["suggest_error"] = str(exc)
    except Exception as exc:  # AI key missing, network down, bad reply: show it, never crash
        context["suggest_error"] = f"Could not get suggestions: {exc}"
    return render_template(request, "partials/cv_suggestions.html", context)


@router.post("/settings/test-smtp", response_class=HTMLResponse)
async def test_smtp_connection(
    request: Request,
    smtp_host: str = Form(""),
    smtp_port: str = Form(""),
    smtp_user: str = Form(""),
    smtp_app_password: str = Form(""),
) -> HTMLResponse:
    """Test email login using form values or saved credentials without sending email."""
    settings: Settings = request.app.state.settings_loader()
    probe = settings.model_copy(deep=True)
    if smtp_host.strip():
        probe.smtp.host = smtp_host.strip()
    if smtp_port.strip():
        try:
            probe.smtp.port = int(smtp_port.strip())
        except ValueError:
            return HTMLResponse('<div class="notice notice-err">Port must be a number.</div>')
    if smtp_user.strip():
        probe.smtp.user = smtp_user.strip()
    if smtp_app_password.strip():
        probe.smtp.app_password = SecretStr(smtp_app_password.strip())

    result = request.app.state.smtp_checker(probe)
    cls = "notice-ok" if result.status == "PASS" else "notice-err"
    detail = html.escape(result.detail)
    return HTMLResponse(f'<div class="notice {cls}">{result.status}: {detail}</div>')


@router.post("/settings/test-llm", response_class=HTMLResponse)
async def test_llm_connection(
    request: Request,
    llm_base_url: str = Form(""),
    llm_api_key: str = Form(""),
) -> HTMLResponse:
    """Test AI provider key using form values or saved credentials."""
    settings: Settings = request.app.state.settings_loader()
    probe = settings.model_copy(deep=True)
    if llm_base_url.strip():
        probe.llm.base_url = llm_base_url.strip()
    if llm_api_key.strip():
        probe.llm.api_key = SecretStr(llm_api_key.strip())

    result = request.app.state.llm_checker(probe)
    cls = "notice-ok" if result.status == "PASS" else "notice-err"
    detail = html.escape(result.detail)
    return HTMLResponse(f'<div class="notice {cls}">{result.status}: {detail}</div>')


@router.post("/settings/sources/wordpress", response_class=HTMLResponse)
async def add_wordpress_source(
    request: Request,
    wp_name: str = Form(""),
    wp_url: str = Form(""),
) -> HTMLResponse:
    """Add a WordPress job site (e.g. jobseeker / https://jobseeker.lk) to config.yaml."""
    settings: Settings = request.app.state.settings_loader()
    config_path: Path = request.app.state.config_path
    env_path: Path = request.app.state.env_path

    name = wp_name.strip()
    url = wp_url.strip().rstrip("/")
    if not name or not url.startswith(("http://", "https://")):
        return render_template(
            request,
            "partials/wordpress_sources.html",
            {
                "request": request,
                "settings": settings,
                "wp_error": "Enter a short name and a valid https:// site URL.",
                "wp_message": "",
            },
            status_code=400,
        )

    updated = settings.model_copy(deep=True)
    updated.sources.wordpress = [b for b in updated.sources.wordpress if b.name != name]
    updated.sources.wordpress.append(WordPressBoardSettings(name=name, url=url))
    saved = save_settings(updated, config_path=config_path, env_path=env_path)
    return render_template(
        request,
        "partials/wordpress_sources.html",
        {
            "request": request,
            "settings": saved,
            "wp_error": "",
            "wp_message": f"Added WordPress site '{name}'.",
        },
    )


@router.post("/settings/sources/wordpress/{name}/delete", response_class=HTMLResponse)
async def delete_wordpress_source(request: Request, name: str) -> HTMLResponse:
    """Remove a WordPress job site from config.yaml."""
    settings: Settings = request.app.state.settings_loader()
    config_path: Path = request.app.state.config_path
    env_path: Path = request.app.state.env_path

    updated = settings.model_copy(deep=True)
    before = len(updated.sources.wordpress)
    updated.sources.wordpress = [b for b in updated.sources.wordpress if b.name != name]
    saved = save_settings(updated, config_path=config_path, env_path=env_path)
    msg = f"Removed '{name}'." if len(saved.sources.wordpress) < before else ""
    return render_template(
        request,
        "partials/wordpress_sources.html",
        {
            "request": request,
            "settings": saved,
            "wp_error": "",
            "wp_message": msg,
        },
    )
