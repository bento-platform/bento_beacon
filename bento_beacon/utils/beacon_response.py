import asyncio
from flask import current_app, g, request, url_for
from .katsu_utils import search_summary_statistics, overview_statistics
from .censorship import (
    censor_count,
    censored_count_by_dataset,
    censored_chart_data,
    get_dataset_rules,
    MESSAGE_FOR_CENSORED_QUERY_WITH_NO_RESULTS,
)
from ..authz.utils import has_count_permissions, has_full_record_permissions
from .exceptions import InvalidQuery
from ..constants import GRANULARITY_BOOLEAN, GRANULARITY_COUNT, GRANULARITY_RECORD


def init_response_data():
    # init so always available at endpoints
    g.response_data = {}
    g.response_info = {}


def add_info_to_response(info):
    add_message({"description": info, "level": "info"})


def add_message(message_obj):
    messages = g.response_info.get("messages", [])
    messages.append(message_obj)
    g.response_info["messages"] = messages


def add_no_results_censorship_message_to_response(thresholds: set):
    add_info_to_response(MESSAGE_FOR_CENSORED_QUERY_WITH_NO_RESULTS)
    # only report a threshold if there is a single one across the datasets queried
    if len(thresholds) == 1:
        add_info_to_response(f"censorship threshold: {thresholds.pop()}")


async def add_stats_to_response(ids, project_id=None, dataset_id=None, ids_by_dataset=None):
    stats = await summary_stats(ids, project_id=project_id, dataset_id=dataset_id, ids_by_dataset=ids_by_dataset)
    if stats:
        g.response_info["bento"] = stats


async def add_overview_stats_to_response(project_id=None, dataset_id=None):
    await add_stats_to_response(None, project_id, dataset_id)


async def summary_stats(ids, project_id=None, dataset_id=None, ids_by_dataset=None):
    """
    Summary statistics for a list of individual ids, or an overview of the scope if ids is None.
    Without full record permissions, each dataset is censored with its own rules and the results added up;
    ids_by_dataset is then required along with ids.
    """
    # several cases where summary stats are not given:

    # 1. no results
    if ids is not None and not ids:
        return {}

    # 2. user does not have count permissions at this scope
    is_datset_level = dataset_id is not None
    if not has_count_permissions(is_datset_level, g.permissions):
        return {}

    # 3. count stats don't make sense for a boolean request, regardless of permissions
    if g.request_data.get("requestedGranularity") == GRANULARITY_BOOLEAN:
        return {}

    if has_full_record_permissions(g.permissions):
        if ids is None:
            return await overview_statistics(project_id=project_id, dataset_id=dataset_id)
        return package_biosample_and_experiment_stats(await search_summary_statistics(ids), 0, 0)

    rules = await get_dataset_rules()

    if ids is None:
        # katsu censors each dataset's overview with that dataset's rules
        return merge_stats(
            await asyncio.gather(*(overview_statistics(r.project_id, d) for d, r in rules.items())),
            include_individuals=True,
        )

    # 4. a dataset with results below its threshold has all summary stats below it as well
    datasets = [d for d, d_ids in (ids_by_dataset or {}).items() if d in rules and len(d_ids) > rules[d].threshold]
    if not datasets:
        return {}

    stats = await asyncio.gather(
        *(search_summary_statistics(ids_by_dataset[d], rules[d].project_id, d) for d in datasets)
    )
    return merge_stats(
        [
            package_biosample_and_experiment_stats(s, rules[d].threshold, rules[d].rounding)
            for d, s in zip(datasets, stats)
        ]
    )


def package_biosample_and_experiment_stats(stats, threshold, rounding):
    phenopacket_dts_stats = stats.get("phenopacket", {}).get("data_type_specific", {})
    experiment_stats = stats.get("experiment", {}).get("data_type_specific", {}).get("experiments", {})

    biosamples = phenopacket_dts_stats.get("biosamples", {})
    biosamples_count = biosamples.get("count", 0)
    sampled_tissue = biosamples.get("sampled_tissue", {})

    experiments_count = experiment_stats.get("count", 0)
    experiment_type = experiment_stats.get("experiment_type", {})

    # convert to bento_public response format
    sampled_tissue_data = [{"label": key, "value": value} for key, value in sampled_tissue.items()]
    experiment_type_data = [{"label": key, "value": value} for key, value in experiment_type.items()]

    return {
        "biosamples": {
            "count": censor_count(biosamples_count, threshold, rounding),
            "sampled_tissue": censored_chart_data(sampled_tissue_data, threshold, rounding),
        },
        "experiments": {
            "count": censor_count(experiments_count, threshold, rounding),
            "experiment_type": censored_chart_data(experiment_type_data, threshold, rounding),
        },
    }


def merge_bins(bin_lists):
    totals = {}
    for bins in bin_lists:
        for b in bins:
            totals[b["label"]] = totals.get(b["label"], 0) + b["value"]
    return [{"label": label, "value": value} for label, value in totals.items()]


def merge_stats(stats_list, include_individuals=False):
    # adds up stats already censored per dataset
    merged = {
        entity: {
            "count": sum(s[entity]["count"] for s in stats_list),
            chart: merge_bins(s[entity][chart] for s in stats_list),
        }
        for entity, chart in (("biosamples", "sampled_tissue"), ("experiments", "experiment_type"))
    }
    if include_individuals:
        merged["individuals"] = {"count": sum(s["individuals"]["count"] for s in stats_list)}
    return merged


def received_request():
    try:
        r = {**g.request_data}
    except AttributeError:
        # don't rethrow, you'll just loop back here again
        r = {}
    finally:
        return r


# --------------------------------------------------------------------
#  Response control flow
#
#  - return requested granularity or a default
#    users with bad permissions are rejected before reaching here
#
#  - apply censorship to bool and count responses to users without P_QUERY_DATA permissions
#    full-record responses are censored elsewhere, typically by rejecting the query
# --------------------------------------------------------------------


def response_granularity():
    # GET requests impossible to handle without a default, since "requestedGranularity" exists only in POST body
    default_g = current_app.config["DEFAULT_GRANULARITY"].get(request.blueprint)
    requested_g = g.request_data.get("requestedGranularity")
    return requested_g if requested_g else default_g


async def build_query_response(ids=None, num_total_results=None, counts_by_dataset=None, full_record_handler=None):
    """
    ids / num_total_results give the exact count, used with full record permissions.
    For everyone else, counts_by_dataset is censored per dataset and added up. Without it (variants),
    the threshold for this request is applied to the exact count, with no rounding.
    """
    granularity = response_granularity()
    full_record = has_full_record_permissions(g.permissions)
    if full_record or counts_by_dataset is None:
        returned_count = len(ids) if num_total_results is None else num_total_results
        if not full_record:
            returned_count = censor_count(returned_count, g.count_threshold, 0)
            if returned_count == 0 and g.count_threshold > 0:
                add_no_results_censorship_message_to_response({g.count_threshold})
    else:
        returned_count = await censored_count_by_dataset(counts_by_dataset)
        if returned_count == 0:
            add_no_results_censorship_message_to_response({r.threshold for r in (await get_dataset_rules()).values()})
    if granularity == GRANULARITY_BOOLEAN:
        return beacon_boolean_response(returned_count)
    if granularity == GRANULARITY_COUNT:
        return beacon_count_response(returned_count)
    if granularity == GRANULARITY_RECORD:
        if full_record_handler is None:
            # user asked for full response where it doesn't exist yet, e.g. in variants
            raise InvalidQuery("record response not available for this entry type")
        result_sets, num_total_results = await full_record_handler(ids)
        return beacon_result_set_response(result_sets, num_total_results)


# --------------------------------
#  response meta
# --------------------------------


def response_meta(returned_schemas, returned_granularity):
    return {
        "beaconId": current_app.config["BEACON_ID"],
        "apiVersion": current_app.config["BEACON_SPEC_VERSION"],
        "returnedSchemas": returned_schemas,
        "returnedGranularity": returned_granularity,
        "receivedRequestSummary": received_request(),
    }


def middleware_meta_callback():
    # meta for error responses from middleware
    # errors don't return schemas or use granularity
    # but strangely both fields are required
    returned_schemas = []
    returned_granularity = None
    return response_meta(returned_schemas, returned_granularity)


# --------------------------------
#  responses
# --------------------------------


def beacon_info_response(info):
    r = {
        "response": info,
        "meta": {
            "beaconId": current_app.config["BEACON_ID"],
            "apiVersion": current_app.config["BEACON_SPEC_VERSION"],
            "returnedSchemas": info_endpoint_schema(),
        },
    }
    info = response_info()
    if info:
        r["info"] = info
    return r


# censored (or not) according to permissions
def beacon_boolean_response(count):
    returned_schemas = []
    returned_granularity = "boolean"
    r = {
        "meta": response_meta(returned_schemas, returned_granularity),
        "responseSummary": {"exists": count > 0},
    }
    info = response_info()
    if info:
        r["info"] = info
    return r


# censored (or not) according to permissions
def beacon_count_response(count):
    returned_schemas = []
    returned_granularity = "count"
    r = {
        "meta": response_meta(returned_schemas, returned_granularity),
        "responseSummary": {"numTotalResults": count, "exists": count > 0},
    }
    info = response_info()
    if info:
        r["info"] = info
    return r


# response from /cohorts and /datasets
# general info only, currently uncensored, could add filtering by permissions if necessary
def beacon_collections_response(results):
    returned_schemas = schemas_this_query()
    returned_granularity = "record"
    r = {
        "meta": response_meta(returned_schemas, returned_granularity),
        "response": results,
        "responseSummary": {"exists": True if results else False},
    }
    info = response_info()
    if info:
        r["info"] = info
    return r


# uncensored full record response, typically for authorized users
# any fine-grained permissions are handled before we get here
# TODO: pagination (ideally after katsu search gets paginated)
def beacon_result_set_response(result_sets, num_total_results):
    returned_schemas = schemas_this_query()
    returned_granularity = "record"
    r = {
        "meta": response_meta(returned_schemas, returned_granularity),
        "responseSummary": {"numTotalResults": num_total_results, "exists": num_total_results > 0},
        "response": {"resultSets": result_sets},
    }
    info = response_info()
    if info:
        r["info"] = info
    return r


def beacon_error_response(message, status_code):
    return {"meta": response_meta([], None), "error": {"errorCode": status_code, "errorMessage": message}}


async def zero_count_response():
    return await build_query_response(ids=[], counts_by_dataset={})


# --------------------------------
#  utils
# --------------------------------


def response_info():
    return getattr(g, "response_info", None)


def info_endpoint_schema():
    path_without_optional_project_id = request.url_rule.rule.removeprefix("/<project_id>")
    return [current_app.config["INFO_ENDPOINTS_SCHEMAS"][path_without_optional_project_id]]


def schemas_this_query():
    endpoint_set = current_app.config["ENTRY_TYPES_DETAILS"][request.blueprint]
    entityType = endpoint_set["entryType"]  # confusion between "entityType" and "entryType" is part of beacon spec
    schema = endpoint_set["defaultSchema"]["id"]
    return [{"entityType": entityType, "schema": schema}]
