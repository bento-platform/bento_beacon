from flask import current_app, g, request
from .exceptions import APIException, InvalidQuery
from .katsu_utils import katsu_censorship_settings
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

    # rules come from the discovery config for this project / dataset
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


async def threshold_retry() -> int:
    await get_censorship_settings_for_this_request()
    return g.count_threshold


async def max_filters_retry() -> int:
    await get_censorship_settings_for_this_request()
    return g.max_filters


async def rounding_retry() -> int:
    await get_censorship_settings_for_this_request()
    return g.count_rounding


async def get_censorship_threshold() -> int:
    user_permissions = g.permissions
    if has_full_record_permissions(user_permissions):
        return 0
    threshold = g.get("count_threshold")
    return threshold if threshold is not None else await threshold_retry()


async def get_count_rounding() -> int:
    user_permissions = g.permissions
    if has_full_record_permissions(user_permissions):
        return 0
    rounding = g.get("count_rounding")
    return rounding if rounding is not None else await rounding_retry()


def round_count(count: int, rounding: int) -> int:
    """
    Rounds to the nearest multiple of rounding, halves up, as katsu does.
    Deterministic on purpose: random noise could be averaged out by repeating a query.
    """
    return count if rounding <= 0 else ((count + rounding // 2) // rounding) * rounding


def censor_count(count: int, threshold: int, rounding: int) -> int:
    """
    Counts at or below the threshold become 0.
    Counts above it are rounded, but never down to 0, so a count that passed the threshold still shows as present.
    """
    if count <= threshold:
        return 0
    return count if rounding <= 0 else max(rounding, round_count(count, rounding))


async def censored_count(count) -> int:
    return censor_count(count, await get_censorship_threshold(), await get_count_rounding())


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
async def censored_chart_data(data) -> list[dict[str, int]]:
    t = await get_censorship_threshold()  # zero with correct permissions
    r = await get_count_rounding()  # each bin is rounded on its own
    return [{"label": d["label"], "value": censor_count(d["value"], t, r)} for d in data if d["value"] > t]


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
