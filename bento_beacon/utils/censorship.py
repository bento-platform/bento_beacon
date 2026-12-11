import asyncio
from typing import NamedTuple
from flask import current_app, g, request
from .exceptions import APIException, InvalidQuery
from .katsu_utils import katsu_censorship_settings, katsu_dataset_scopes
from ..authz.utils import has_full_record_permissions

MESSAGE_FOR_CENSORED_QUERY_WITH_NO_RESULTS = "No results. Either none were found, or the query produced results numbering at or below the threshold for censorship."


async def set_censorship() -> None:
    reject_query_if_not_permitted()
    await get_censorship_settings_for_this_request()
    await reject_if_too_many_filters()


async def censorship_settings_lookup() -> tuple[int, int, int]:
    # we're "before request" but request already parsed
    view_args = request.view_args if request.view_args else {}
    query = g.beacon_query if g.beacon_query else {}
    project_id = view_args.get("project_id")
    dataset_id = query.get("dataset_id")

    max_filters, count_threshold, count_rounding = await katsu_censorship_settings(
        project_id=project_id, dataset_id=dataset_id
    )
    if max_filters is None or count_threshold is None:
        raise APIException(
            message="error reading censorship settings from katsu: "
            + f"project_id: {project_id}, dataset_id: {dataset_id}, max_filters: {max_filters}, count_threshold: {count_threshold}"
        )

    current_app.logger.info(
        f"censorship for this request: {max_filters}, count_threshold: {count_threshold}, count_rounding: {count_rounding}"
    )
    return max_filters, count_threshold, count_rounding


async def get_censorship_settings_for_this_request() -> None:

    # XXXXXXXXXXXXx requires katsu patch (pr-564) for correct boolean permissions response
    # otherwise incorrectly returns 0 for max query params
    g.max_filters, g.count_threshold, g.count_rounding = await censorship_settings_lookup()


async def max_filters_retry() -> int:
    await get_censorship_settings_for_this_request()
    return g.max_filters


class DatasetRules(NamedTuple):
    project_id: str
    threshold: int
    rounding: int


async def _rules_for_dataset(project_id: str, dataset_id: str) -> DatasetRules | None:
    """
    None if katsu fails or has no threshold for this dataset: the dataset is then fully censored.
    """
    try:
        _, threshold, rounding = await katsu_censorship_settings(project_id=project_id, dataset_id=dataset_id)
    except APIException:
        threshold = None
    if threshold is None:
        current_app.logger.error(
            "error reading censorship settings from katsu, censoring dataset: "
            + f"project_id: {project_id}, dataset_id: {dataset_id}"
        )
        return None
    return DatasetRules(project_id, threshold, rounding)


async def get_dataset_rules() -> dict[str, DatasetRules]:
    """
    Censorship rules for every dataset in the scope of this request, keyed by dataset id.
    Aggregated counts are censored per dataset with these, then added up.
    A dataset whose rules can't be read is left out, so it adds nothing.
    """
    if (rules := g.get("dataset_rules")) is not None:
        return rules

    view_args = request.view_args if request.view_args else {}
    project_id = view_args.get("project_id")
    dataset_id = g.beacon_query.get("dataset_id")
    if dataset_id:
        # the rules for this request are already the dataset's own
        g.dataset_rules = {dataset_id: DatasetRules(project_id, g.count_threshold, g.count_rounding)}
        return g.dataset_rules

    scopes = await katsu_dataset_scopes(project_id)
    results = await asyncio.gather(*(_rules_for_dataset(p, d) for p, d in scopes))
    rules = {d: r for (_, d), r in zip(scopes, results) if r is not None}
    # if no dataset's rules can be read, katsu is likely down: report an error, not "no results"
    if scopes and not rules:
        raise APIException(
            message=f"error reading censorship settings from katsu for any dataset: project_id: {project_id}"
        )
    g.dataset_rules = rules
    return g.dataset_rules


def round_count(count: int, rounding: int) -> int:
    """
    Rounds to the nearest multiple of rounding, halves up, as katsu does.
    """
    return count if rounding <= 0 else ((count + rounding // 2) // rounding) * rounding


def censor_count(count: int, threshold: int, rounding: int) -> int:
    """
    Counts at or below the threshold become 0. Counts above it are rounded.
    """
    if count <= threshold:
        return 0
    return count if rounding <= 0 else max(rounding, round_count(count, rounding))


async def censored_count_by_dataset(counts_by_dataset: dict[str, int]) -> int:
    """
    Censors each dataset's count with that dataset's own rules, then adds them up, as katsu does.
    Counts for datasets outside the request scope are left out.
    """
    rules = await get_dataset_rules()
    return sum(
        censor_count(count, rules[d].threshold, rules[d].rounding)
        for d, count in counts_by_dataset.items()
        if d in rules
    )


# we don't have the same option of returning zero here
async def get_max_filters() -> int:
    max_filters = g.get("max_filters")
    return max_filters if max_filters is not None else await max_filters_retry()


# ugly side-effect code, but keeps censorship code together
async def reject_if_too_many_filters() -> None:
    user_permissions = g.permissions
    if has_full_record_permissions(user_permissions):
        return
    max_filters = await get_max_filters()
    request_filters = g.get("request_data", {}).get("filters", [])
    # a variant query counts as a single filter
    variants_query = g.get("beacon_query", {}).get("variants_query")
    total_filters = len(request_filters) + (1 if variants_query else 0)
    if total_filters > max_filters:
        raise InvalidQuery(f"too many filters in request, maximum of {max_filters} permitted")


# at some point may want to show censored fields as zero rather than removing entirely
def censored_chart_data(data, threshold: int, rounding: int) -> list[dict[str, int]]:
    # each bin is rounded on its own
    return [
        {"label": d["label"], "value": censor_count(d["value"], threshold, rounding)}
        for d in data
        if d["value"] > threshold
    ]


def query_has_phenopacket_filter() -> bool:
    return bool(g.beacon_query["phenopacket_filters"])


def query_has_experiment_filter() -> bool:
    return bool(g.beacon_query["experiment_filters"])


# some anonymous queries are not permitted
def reject_query_if_not_permitted() -> None:
    user_permissions = g.permissions
    if (
        has_full_record_permissions(user_permissions)
        or not current_app.config["CENSORED_METADATA_QUERY_USES_DISCOVERY_CONFIG_ONLY"]
    ):
        return
    if query_has_phenopacket_filter() or query_has_experiment_filter():
        raise InvalidQuery("insufficient permissions for this request, use filters from discovery config only")
