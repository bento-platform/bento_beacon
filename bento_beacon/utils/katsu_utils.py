import aiohttp
from flask import current_app
from functools import reduce
from json import JSONDecodeError
from urllib.parse import urlencode, urlsplit, urlunsplit

from .exceptions import APIException, InvalidQuery, InvalidFilterError
from .http import tcp_connector
from typing import Literal
from ..authz.access import create_access_header_or_fall_back
from ..authz.headers import auth_header_from_request

RequiresAuthOptions = Literal["none", "forwarded", "full"]

BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE = "error calling katsu metadata service"
KATSU_BAD_DISCOVERY_KEY_MESSAGE = "Unsupported field used in query"
KATSU_BAD_DISCOVERY_VALUE_MESSAGE = "Invalid value used in field query"


async def katsu_matches_by_dataset(
    beacon_filters, datatype, get_biosample_ids=False, project_id=None, dataset_id=None
) -> dict[str, list]:
    payload = katsu_json_payload(beacon_filters, datatype, get_biosample_ids)
    response = await katsu_post(payload, project_id=project_id, dataset_id=dataset_id)
    results = response.get("results")

    if results is None:
        raise APIException(message=BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE)

    # empty if response correct but nothing found
    return {d: value.get("matches") for d, value in results.items() if value.get("data_type") == datatype}


async def katsu_filters_query(beacon_filters, datatype, get_biosample_ids=False, project_id=None, dataset_id=None):
    matches_by_dataset = await katsu_matches_by_dataset(
        beacon_filters, datatype, get_biosample_ids, project_id=project_id, dataset_id=dataset_id
    )
    # possibly multiple projects/datasets, combine results
    # consider splitting results here once gohan is scoped
    return list({match for matches in matches_by_dataset.values() for match in matches})


async def individual_ids_by_dataset(individual_ids, project_id=None, dataset_id=None) -> dict[str, list]:
    if not individual_ids:
        return {}
    filters = [{"id": "subject.id", "operator": "#in", "value": individual_ids}]
    matches = await katsu_matches_by_dataset(filters, "phenopacket", project_id=project_id, dataset_id=dataset_id)
    return {d: list(set(ids)) for d, ids in matches.items()}


async def katsu_filters_and_sample_ids_query(beacon_filters, datatype, sample_ids, project_id=None, dataset_id=None):

    # empty query
    if not beacon_filters and not sample_ids:
        return []

    # okay if sample_ids is empty, just don't add "in" statement if missing
    filters_copy = beacon_filters[:]
    if sample_ids:
        filters_copy.append({"id": "biosamples.[item].id", "operator": "#in", "value": sample_ids})
    return await katsu_filters_query(filters_copy, datatype, project_id=project_id, dataset_id=dataset_id)


async def katsu_post(payload, endpoint=None, project_id=None, dataset_id=None):
    c = current_app.config

    # awkward default since current_app not available in function params
    endpoint = c["KATSU_SEARCH_ENDPOINT"] if endpoint is None else endpoint

    query_dict = {}
    if project_id is not None:
        query_dict["project"] = project_id
    if dataset_id is not None:
        query_dict["dataset"] = dataset_id

    url = c["KATSU_BASE_URL"] + endpoint + ("?" + urlencode(query_dict) if query_dict else "")

    current_app.logger.debug(f"calling katsu url {url}")

    try:
        async with aiohttp.ClientSession(connector=tcp_connector(c)) as s:
            async with s.post(
                url, headers=await create_access_header_or_fall_back(), timeout=c["KATSU_TIMEOUT"], json=payload
            ) as r:

                katsu_response = await r.json()

    except (JSONDecodeError, aiohttp.ContentTypeError) as e:
        # katsu html-formatted error responses caught here
        # older requests library raised JSONDecodeError for unexpected html
        # aiohttp uses ContentTypeError instead, and raises JSONDecodeError only for malformed json
        current_app.logger.error(f"katsu error: error reading katsu response from POST {url}")
        raise APIException(message=BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE)
    if not r.ok:
        current_app.logger.error(f"katsu error, status: {r.status}, message: {katsu_response.get('message')}")
        raise APIException(message=BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE)

    return katsu_response


async def katsu_get(
    endpoint,
    entity_id=None,
    project_id=None,
    dataset_id=None,
    query_dict=None,
    requires_auth: RequiresAuthOptions = "none",
):
    c = current_app.config
    katsu_base_url = c["KATSU_BASE_URL"]
    timeout = c["KATSU_TIMEOUT"]

    query_dict = {} if query_dict is None else query_dict

    if project_id is not None:
        query_dict["project"] = project_id
    if dataset_id is not None:
        query_dict["dataset"] = dataset_id

    # construct request url
    url_components = urlsplit(katsu_base_url)
    id_param = "/" + entity_id if entity_id is not None else ""
    query_url = urlunsplit(
        (
            url_components.scheme,
            url_components.netloc,
            url_components.path + endpoint + id_param,
            urlencode(query_dict),
            url_components.fragment,
        )
    )

    headers = {}
    if requires_auth == "forwarded":
        headers = auth_header_from_request()
    elif requires_auth == "full":
        headers = await create_access_header_or_fall_back()
    try:
        async with aiohttp.ClientSession(connector=tcp_connector(c)) as s:
            async with s.get(query_url, headers=headers, timeout=timeout) as r:
                katsu_response = await r.json()

    except (JSONDecodeError, aiohttp.ContentTypeError) as e:
        # katsu html-formatted error responses caught here
        # older requests library raised JSONDecodeError for unexpected html
        # aiohttp uses ContentTypeError instead, and raises JSONDecodeError only for malformed json
        current_app.logger.error(f"katsu error: error reading katsu response from GET {query_url}")
        raise APIException(message=BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE)

    if not r.ok:
        if bad_filter := katsu_bad_discovery_field_or_value(katsu_response):
            raise InvalidFilterError(bad_filter)
        # else generic bad request response
        current_app.logger.error(f"katsu error, status: {r.status}, message: {katsu_response.get('message')}")
        raise APIException(message=BEACON_ERROR_MESSAGE_FOR_KATSU_FAILURE)

    return katsu_response


# -------------------------------------------------------
#       search using katsu public config
# -------------------------------------------------------


async def search_from_config(config_filters, project_id=None, dataset_id=None):
    # query error checking handled in katsu
    query_dict = {cf["id"]: cf["value"] for cf in config_filters}
    response = await katsu_get(
        current_app.config["KATSU_BEACON_SEARCH"],
        project_id=project_id,
        dataset_id=dataset_id,
        query_dict=query_dict,
        requires_auth="full",
    )
    return response.get("matches", [])


async def get_katsu_config_search_fields(project_id=None, dataset_id=None):
    fields = await katsu_get(
        current_app.config["KATSU_PUBLIC_CONFIG_ENDPOINT"],
        project_id=project_id,
        dataset_id=dataset_id,
        requires_auth="forwarded",
    )
    current_app.config["KATSU_CONFIG_SEARCH_FIELDS"] = fields
    return fields


def katsu_bad_discovery_field_or_value(response: dict) -> str | None:
    errors = response.get("errors", [])
    for e in errors:
        # each message is also an array
        msg_array = e.get("message", [])
        for m in msg_array:
            if not isinstance(m, str):
                continue
            if m.startswith(KATSU_BAD_DISCOVERY_KEY_MESSAGE):
                bad_key = m.removeprefix(f"{KATSU_BAD_DISCOVERY_KEY_MESSAGE}: ")
                return bad_key
            if m.startswith(KATSU_BAD_DISCOVERY_VALUE_MESSAGE):
                bad_value = m.removeprefix(f"{KATSU_BAD_DISCOVERY_VALUE_MESSAGE}: ").split()[0]
                return bad_value
    return None


# -------------------------------------------------------
#       query conversion
# -------------------------------------------------------


katsu_operator_mapping = {"=": "#eq", "<": "#lt", "<=": "#le", ">": "#gt", ">=": "#ge"}


# convert an individual beacon filter into bento format
def bento_query_expression(q):
    # break up phenopackets property name with "#resolve" appended at the front
    katsu_key = ["#resolve", *q["id"].split(".")]

    beacon_value = q["value"]
    has_wildcard = "%" in beacon_value

    # reject meaningless cases
    if has_wildcard and q["operator"] in ("<", "<=", ">", ">="):
        raise InvalidQuery("cannot interpret wildcard character '%' with an inequality operator (<, <=, >, >=)")

    # separate handling for negation
    if q["operator"] == "!":
        op = "#ilike" if has_wildcard else "#eq"
        return ["#not", [op, katsu_key, beacon_value]]

    # separate handling for in/list (never negated)
    if q["operator"] == "#in":
        return ["#in", katsu_key, ["#list", *beacon_value]]

    # all other cases
    katsu_op = "#ilike" if has_wildcard else katsu_operator_mapping[q["operator"]]
    return [katsu_op, katsu_key, beacon_value]


# convert an array of beacon filters into an array of bento query terms
def expression_array(terms):
    return list(map(bento_query_expression, terms))


# produce a bento query expression tree from a list of beacon filters
def bento_expression_tree(terms):
    return {} if not terms else reduce(lambda x, y: ["#and", x, y], expression_array(terms))


def katsu_json_payload(filters, datatype, get_biosample_ids):

    id_type = "subject"

    if get_biosample_ids:
        if datatype == "phenopacket":
            id_type = "biosamples"  # plural
        if datatype == "experiment":
            id_type = "biosample"

    return {
        "data_type": datatype,
        "query": bento_expression_tree(filters),
        "output": "values_list",
        "field": [id_type, "id"],
    }


# -------------------------------------------------------
#       filtering terms
# -------------------------------------------------------


async def katsu_config_filtering_terms(project_id, dataset_id):
    filtering_terms = []
    sections = (await get_katsu_config_search_fields(project_id=project_id, dataset_id=dataset_id)).get("sections", [])
    for section in sections:
        for field in section["fields"]:
            field_definition = field["definition"]
            filtering_term = {
                "type": "alphanumeric",
                "id": field["id"],
                "label": field_definition["title"],
                #
                # longer label / helptext
                "description": field_definition.get("description", ""),
                #
                # bento internal use fields
                "bento": {"section": section["section_title"], "mapping": field_definition["mapping"]},
                #
                # as of beacon 2.1.1
                "values": field["options"],
                #
                # unimplemented proposal: https://github.com/ga4gh-beacon/beacon-v2/issues/115
                # proposal is for path in beacon spec, so our mapping does not match exactly
                # "target": f["mapping"]
                #
                # possible todo: "scopes" field
                # beacon spec field, not to be confused with bento scope
                # filter scope for us is always all queryable entities in this beacon, but that can vary per beacon
                # we can infer this from the queryable endpoints / blueprints that are active
            }

            # optional field not in spec
            if units := field_definition.get("config", {}).get("units"):
                filtering_term["units"] = units

            filtering_terms.append(filtering_term)

    return filtering_terms


async def get_filtering_terms(project_id, dataset_id):
    # add ontology filters here when we start supporting ontologies
    # could also add filters for phenopacket and experiment queries if user has correct permissions
    return await katsu_config_filtering_terms(project_id, dataset_id)


# -------------------------------------------------------
#       utils
# -------------------------------------------------------


async def katsu_total_individuals_count(project_id=None, dataset_id=None):
    c = current_app.config
    endpoint = c["KATSU_INDIVIDUALS_ENDPOINT"]
    count_response = await katsu_get(
        endpoint, query_dict={"page_size": "1"}, requires_auth="full", project_id=project_id, dataset_id=dataset_id
    )
    count = count_response.get("count")
    return count


async def katsu_projects(project_id=None):
    return await katsu_get(
        current_app.config["KATSU_PROJECTS_ENDPOINT"],
        entity_id=project_id,
        query_dict={"format": "phenopackets"},
        requires_auth="forwarded",
    )


async def katsu_datasets(project_id=None):
    # katsu /datasets endpoint not scoped, so call /projects and read from there
    datasets = []
    response = await katsu_projects(project_id=project_id)

    if project_id is not None:  # single project
        datasets.extend(response.get("datasets", []))
    else:  # multiple projects
        projects = response.get("results", [])
        for p in projects:
            datasets.extend(p.get("datasets"))

    return datasets


async def katsu_dataset_scopes(project_id=None) -> list[tuple[str, str]]:
    """
    (project id, dataset id) for every dataset in a project, or in the whole instance.
    """
    response = await katsu_get(
        current_app.config["KATSU_PROJECTS_ENDPOINT"],
        entity_id=project_id,
        # katsu paginates the project list, ask for the largest page
        query_dict={} if project_id else {"page_size": "10000"},
        requires_auth="none",
    )
    projects = [response] if project_id is not None else response.get("results", [])
    return [(p["identifier"], d["identifier"]) for p in projects for d in p.get("datasets", [])]


async def katsu_dataset_by_id(id, project_id=None):
    datasets = await katsu_datasets(project_id=project_id)
    result = [d for d in datasets if d.get("identifier") == id]
    if result:
        return result[0]
    return {}  # or return None?


async def phenopackets_for_ids(ids, project_id, dataset_id):
    # retrieve from katsu search
    payload = {"data_type": "phenopacket", "query": ["#in", ["#resolve", "subject", "id"], ["#list", *ids]]}
    endpoint = current_app.config["KATSU_SEARCH_ENDPOINT"]
    return await katsu_post(payload, endpoint=endpoint, project_id=project_id, dataset_id=dataset_id)


async def biosample_ids_for_individuals(individual_ids):
    if not individual_ids:
        return []
    filters = [{"id": "subject.id", "operator": "#in", "value": individual_ids}]
    return await katsu_filters_query(filters, "phenopacket", get_biosample_ids=True)


# summary based on ids, optionally narrowed to a project / dataset
async def search_summary_statistics(ids, project_id=None, dataset_id=None):
    endpoint = current_app.config["KATSU_SEARCH_OVERVIEW"]
    payload = {"id": ids}
    return await katsu_post(payload, endpoint, project_id=project_id, dataset_id=dataset_id)


async def overview_statistics(project_id=None, dataset_id=None):
    # call katsu for censored public overview
    stats = await katsu_get(
        current_app.config["KATSU_BEACON_SEARCH"],
        project_id=project_id,
        dataset_id=dataset_id,
        requires_auth="forwarded",
    )

    # here we mostly pass katsu response unmodified
    # extra handling is for edge case where total count is below threshold, when katsu doesn't return any data at all
    individuals_count = stats.get("count", 0)
    biosamples_data = stats.get("biosamples", {})
    experiments_data = stats.get("experiments", {})

    return {
        "biosamples": {
            "count": biosamples_data.get("count", 0),
            "sampled_tissue": biosamples_data.get("sampled_tissue", []),
        },
        "experiments": {
            "count": experiments_data.get("count", 0),
            "experiment_type": experiments_data.get("experiment_type", []),
        },
        "individuals": {"count": individuals_count},
    }


async def katsu_censorship_settings(project_id=None, dataset_id=None) -> tuple[int | None, int | None, int]:
    rules = await katsu_get(
        current_app.config["KATSU_PUBLIC_RULES"],
        project_id=project_id,
        dataset_id=dataset_id,
        requires_auth="forwarded",
    )
    max_filters = rules.get("max_query_parameters")
    count_threshold = rules.get("count_threshold")
    count_rounding = rules.get("count_rounding") or 0
    # return even if None
    return max_filters, count_threshold, count_rounding
