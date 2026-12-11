import pytest
import re
from copy import deepcopy
from html import unescape
from aiohttp import ClientError
from bento_beacon.utils.exceptions import InvalidFilterError
from .data.service_responses import (
    katsu_projects_response,
    katsu_public_rules_response,
    katsu_public_rules_with_rounding_response,
    katsu_config_search_fields_response,
    gohan_search_response,
    katsu_private_search_response,
    katsu_private_search_response_no_results,
    katsu_private_search_for_files,
    katsu_private_search_for_phenopackets,
    katsu_private_search_failure,
    katsu_public_search_response,
    katsu_private_search_overview_response,
    katsu_individuals_response,
    katsu_scope_error_response,
    token_response,
    drs_query_response,
    service_down_html_response,
    katsu_response_for_unknown_discovery_config_field,
    katsu_response_for_unknown_discovery_config_value,
    katsu_generic_bad_request_response,
)

from .conftest import (
    validate_response,
    TOKEN_ENDPOINT_CONFIG_RESPONSE,
)

RESPONSE_SPEC_FILENAMES = {
    "info": "beaconInfoResponse.json",
    "service-info": "ga4gh-service-info-1-0-0-schema.json",
    "map": "beaconMapResponse.json",
    "configuration": "beaconConfigurationResponse.json",
    "entry_types": "beaconEntryTypesResponse.json",
    "filtering_terms": "beaconFilteringTermsResponse.json",
    "count_response": "beaconCountResponse.json",
    "collections_response": "beaconCollectionsResponse.json",
    "results_set_response": "beaconResultsetsResponse.json",
    "error": "beaconErrorResponse.json",
}


# --------------------------------------------------------
# mocks
# --------------------------------------------------------

BEACON_REQUEST_BODY = {
    "meta": {"apiVersion": "2.0.0"},
    "query": {
        "requestParameters": {
            "g_variant": {"referenceName": "3", "start": [189631388], "assemblyId": "GRCh38", "end": [189897276]}
        },
        "filters": [{"id": "sex", "operator": "=", "value": "FEMALE"}],
    },
    "bento": {"showSummaryStatistics": True},
}


PROJECT_1 = "fake_project_123"
PROJECT_1_DATASET = "abc123"
PROJECT_2 = "fake_project_345"
PROJECT_2_DATASET = "dataset-345-01"
PROJECT_2_DATASET_2 = "dataset-345-02"

DATASET_SCOPED_BEACON_REQUEST_BODY = deepcopy(BEACON_REQUEST_BODY)
DATASET_SCOPED_BEACON_REQUEST_BODY["query"]["datasets"] = {"datasetIds": [PROJECT_1_DATASET]}

BEACON_TOO_MANY_DATASETS = deepcopy(BEACON_REQUEST_BODY)
BEACON_TOO_MANY_DATASETS["query"]["datasets"] = {"datasetIds": [PROJECT_1_DATASET, "a-second-dataset"]}

BEACON_FULL_RECORD_REQUEST_BODY = deepcopy(BEACON_REQUEST_BODY)
BEACON_FULL_RECORD_REQUEST_BODY["query"]["requestedGranularity"] = "record"

BEACON_BOOL_REQUEST_BODY = deepcopy(BEACON_REQUEST_BODY)
BEACON_BOOL_REQUEST_BODY["query"]["requestedGranularity"] = "boolean"

BEACON_PHENOPACKET_QUERY = deepcopy(BEACON_REQUEST_BODY)
BEACON_PHENOPACKET_QUERY["query"]["filters"] = [
    {"id": "phenopacket.diseases/term.label", "operator": "=", "value": "COVID-19"}
]

BEACON_BAD_CONFIG_FIELD_REQUEST_BODY = deepcopy(BEACON_REQUEST_BODY)
BEACON_BAD_CONFIG_FIELD_REQUEST_BODY["query"]["filters"] = [{"id": "trepanation", "operator": "=", "value": "true"}]

BEACON_BAD_CONFIG_VALUE_REQUEST_BODY = deepcopy(BEACON_REQUEST_BODY)
BEACON_BAD_CONFIG_VALUE_REQUEST_BODY["query"]["filters"] = [
    {"id": "date_of_consent", "operator": "=", "value": "DecembNever"}
]

BEACON_TOO_MANY_FILTERS_REQUEST = deepcopy(BEACON_REQUEST_BODY)
BEACON_TOO_MANY_FILTERS_REQUEST["query"]["requestParameters"] = {}
BEACON_TOO_MANY_FILTERS_REQUEST["query"]["filters"] = [
    {"id": "sex", "operator": "=", "value": "FEMALE"},
    {"id": "phenotypic_features", "operator": "=", "value": "Myalgia"},
    {"id": "diseases", "operator": "=", "value": "diabetes mellitus"},
]

BEACON_PHENOPACKETS_FILTER_REQUEST = deepcopy(BEACON_REQUEST_BODY)
BEACON_PHENOPACKETS_FILTER_REQUEST["query"]["requestParameters"] = {}
BEACON_PHENOPACKETS_FILTER_REQUEST["query"]["filters"] = [
    {"id": "phenopacket.diseases/term.label", "operator": "=", "value": "COVID-19"}
]


# aios includes query params when matching urls
KATSU_QUERY_PARAMS = "sex=FEMALE"
KATSU_QUERY_PARAMS_PROJECT_SCOPED = f"project={PROJECT_1}&sex=FEMALE"
KATSU_QUERY_PARAMS_DATASET_SCOPED = f"dataset={PROJECT_1_DATASET}&project={PROJECT_1}&sex=FEMALE"
KATSU_BAD_FIELD_QUERY_PARAM = "trepanation=true"
KATSU_BAD_VALUE_QUERY_PARAM = "date_of_consent=DecembNever"

GOHAN_QUERY_PARAMS = "assemblyId=GRCh38&chromosome=3&getSampleIdsOnly=True&lowerBound=189631389&upperBound=189897276"

HANDOVER_FILES = [
    "HG00100.vcf.gz",
    "HG00102.vcf.gz",
]


def mock_retrieve_token(app_config, aio):
    openid_config_url = app_config["OPENID_CONFIG_URL"]
    token_url = app_config["AUTHZ_URL"] + "/fake/token"
    aio.get(openid_config_url, payload=TOKEN_ENDPOINT_CONFIG_RESPONSE)
    aio.post(token_url, payload=token_response, repeat=True)


# checked permissions (in order):
# "query:data"
# "download:data"
# "query:project_level_counts"
# "query:project_level_boolean"
# "query:dataset_level_counts"
# "query:dataset_level_boolean"


def mock_permissions_all(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[True, True, True, True, True, True, True]]})


def mock_permissions_all_except_download(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[True, False, True, True, True, True, True]]})


def mock_permissions_none(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[False, False, False, False, False, False, False]]})


def mock_permissions_project_counts(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[False, False, True, True, True, True]]})


def mock_permissions_dataset_counts_for_non_dataset_resource(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[False, False, False, False, True, True]]})


# does not include project permissions
def mock_permissions_dataset_counts_for_dataset_resource(app_config, aio):
    mock_retrieve_token(app_config, aio)
    authz_evaluate_url = app_config["AUTHZ_URL"] + "/policy/evaluate"
    aio.post(authz_evaluate_url, payload={"result": [[False, False, True, True]]})


def mock_katsu_public_rules(app_config, aio, project_id=None, dataset_id=None, rules=katsu_public_rules_response):
    params = ""
    if dataset_id or project_id:
        params = "?"
        if dataset_id:
            params += f"dataset={PROJECT_1_DATASET}&"
        if project_id:
            params += f"project={PROJECT_1}"
    public_rules_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PUBLIC_RULES"] + params
    aio.get(public_rules_url, payload=rules)


def mock_katsu_public_rules_mismatched_scope(app_config, aio):
    mismatched_rules_url = (
        app_config["KATSU_BASE_URL"]
        + app_config["KATSU_PUBLIC_RULES"]
        + f"?dataset={PROJECT_1_DATASET}&project={PROJECT_2}"
    )
    aio.get(mismatched_rules_url, payload=katsu_scope_error_response)


def mock_katsu_projects(app_config, aio):
    projects_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PROJECTS_ENDPOINT"] + "?format=phenopackets"
    aio.get(projects_url, payload=katsu_projects_response)


def mock_katsu_public_search_fields(app_config, aio, project_id=None):
    search_fields_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PUBLIC_CONFIG_ENDPOINT"]
    if project_id:
        search_fields_url += f"?project={project_id}"
    aio.get(search_fields_url, payload=katsu_config_search_fields_response)


def mock_katsu_public_search_no_query(app_config, aio):
    public_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"]
    aio.get(public_search_url, payload=katsu_public_search_response)


def mock_katsu_public_search_query(app_config, aio, query_params):
    public_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"] + "?" + query_params
    aio.get(public_search_url, payload=katsu_public_search_response)


def mock_katsu_private_search_query(app_config, aio):
    private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    aio.post(private_search_url, payload=katsu_private_search_response)


def mock_katsu_private_search_query_no_results(app_config, aio):
    private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    aio.post(private_search_url, payload=katsu_private_search_response_no_results)


def mock_katsu_private_search_for_handover_files(app_config, aio):
    private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    aio.post(private_search_url, payload=katsu_private_search_for_files)


def mock_katsu_private_search_for_phenopackets(app_config, aio):
    private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    aio.post(private_search_url, payload=katsu_private_search_for_phenopackets)


def mock_katsu_private_search_error_response(app_config, aio):
    private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    aio.post(private_search_url, status=500, payload=katsu_private_search_failure)


def mock_katsu_private_search_query_scoped(app_config, aio, project_id=None, dataset_id=None):
    private_search_url = (
        app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"] + "?" + f"project={project_id}"
    )
    if dataset_id:
        private_search_url += f"&dataset={dataset_id}"
    aio.post(private_search_url, payload=katsu_private_search_response)


def mock_katsu_private_search_matches(app_config, aio, matches_by_dataset, query=""):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"] + query
    results = {d: {"data_type": "phenopacket", "matches": m} for d, m in matches_by_dataset.items()}
    aio.post(url, payload={"results": results})


def mock_katsu_dataset_list(app_config, aio):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PROJECTS_ENDPOINT"] + "?page_size=10000"
    aio.get(url, payload=katsu_projects_response)


def mock_two_datasets_with_different_rules(app_config, aio):
    # instance rules, then one rounding to 5 and one to 10
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_dataset_list(app_config, aio)
    for project, dataset, rounding in (
        (PROJECT_1, PROJECT_1_DATASET, 5),
        (PROJECT_2, PROJECT_2_DATASET, 10),
        (PROJECT_2, PROJECT_2_DATASET_2, 0),
    ):
        url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PUBLIC_RULES"] + f"?dataset={dataset}&project={project}"
        aio.get(url, payload={**katsu_public_rules_response, "count_rounding": rounding})


def mock_katsu_private_search_overview(app_config, aio, query=""):
    search_overview_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_OVERVIEW"] + query
    aio.post(search_overview_url, payload=katsu_private_search_overview_response)


def mock_katsu_individuals(app_config, aio):
    individuals_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_INDIVIDUALS_ENDPOINT"] + "?page_size=1"
    aio.get(individuals_url, payload=katsu_individuals_response)


def mock_katsu_individuals_scoped(app_config, aio):
    individuals_url = (
        app_config["KATSU_BASE_URL"] + app_config["KATSU_INDIVIDUALS_ENDPOINT"] + f"?page_size=1&project={PROJECT_1}"
    )
    aio.get(individuals_url, payload=katsu_individuals_response)


def mock_katsu_bad_discovery_key_response(app_config, aio, query_params):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"] + "?" + query_params
    aio.get(url, status=400, payload=katsu_response_for_unknown_discovery_config_field)


def mock_katsu_bad_discovery_value_response(app_config, aio, query_params):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"] + "?" + query_params
    aio.get(url, status=400, payload=katsu_response_for_unknown_discovery_config_value)


def mock_katsu_generic_bad_request_response(app_config, aio, query_params):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"] + "?" + query_params
    aio.get(url, status=400, payload=katsu_generic_bad_request_response)


def mock_gohan_overview(app_config, aio):
    gohan_overview_url = app_config["GOHAN_BASE_URL"] + app_config["GOHAN_OVERVIEW_ENDPOINT"]
    aio.get(gohan_overview_url, payload=gohan_search_response)


def mock_gohan_query(app_config, aio):
    gohan_search_url = app_config["GOHAN_BASE_URL"] + app_config["GOHAN_SEARCH_ENDPOINT"] + "?" + GOHAN_QUERY_PARAMS
    aio.get(gohan_search_url, payload=gohan_search_response)


def mock_service_down_response(aio, method, url):
    if method == "POST":
        aio.post(url, status=404, body=service_down_html_response, content_type="text/html")
    if method == "GET":
        aio.get(url, status=404, body=service_down_html_response, content_type="text/html")


def mock_service_empty_response(aio, method, url):
    if method == "POST":
        aio.post(url, payload={})
    if method == "GET":
        aio.get(url, payload={})


def mock_service_client_error(aio, method, url):
    if method == "POST":
        aio.post(url, exception=ClientError)
    if method == "GET":
        aio.get(url, exception=ClientError)


def mock_drs_queries(app_config, aio):
    for vcf in HANDOVER_FILES:
        drs_query_url = app_config["DRS_URL"] + "/search?name=" + vcf
        aio.get(drs_query_url, payload=drs_query_response)


# --------------------------------------------------------
# info endpoints
# --------------------------------------------------------


def test_service_info(app_config, client, aio):
    mock_katsu_projects(app_config, aio)
    response = client.get("/service-info")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["service-info"])


def test_service_info_scoped(app_config, client, aio):
    mock_katsu_projects(app_config, aio)
    response = client.get(f"/{PROJECT_1}/service-info")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["service-info"])


def test_root(app_config, client, aio):
    mock_katsu_projects(app_config, aio)  # scope check before request
    mock_katsu_projects(app_config, aio)  # collecting dataset descriptions
    response = client.get("/")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["info"])


def test_info(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_projects(app_config, aio)
    mock_katsu_public_search_no_query(app_config, aio)
    mock_katsu_individuals(app_config, aio)
    mock_gohan_overview(app_config, aio)
    response = client.get("/info")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["info"])


def test_map(app_config, client, aio):
    mock_katsu_projects(app_config, aio)
    response = client.get("/map")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["map"])


def test_entry_types(app_config, client, aio):
    mock_katsu_projects(app_config, aio)
    response = client.get("/entry_types")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["entry_types"])


def test_configuration_endpoint(app_config, client, aio):
    mock_katsu_projects(app_config, aio)
    response = client.get("/configuration")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["configuration"])


def test_filtering_terms(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_projects(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_fields(app_config, aio)
    response = client.get("/filtering_terms")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["filtering_terms"])


def test_filtering_terms_scoped(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_projects(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1)
    mock_katsu_public_search_fields(app_config, aio, project_id=PROJECT_1)
    response = client.get(f"{PROJECT_1}/filtering_terms")
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["filtering_terms"])


def test_overview(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_projects(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_individuals(app_config, aio)
    mock_katsu_public_search_no_query(app_config, aio)
    mock_gohan_overview(app_config, aio)
    response = client.get("/overview")

    # /overview endpoint is bento-only, does not exist in beacon spec
    # currently matches the /info response but with an extra "overview" field in the response.
    assert response.status_code == 200
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["info"])
    assert "overview" in response.get_json().get("response")


# --------------------------------------------------------
# entities
# --------------------------------------------------------


def test_datasets(app_config, client, aio):
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_projects(app_config, aio)
    mock_permissions_all(app_config, aio)
    response = client.get("/datasets")
    assert response.status_code == 200
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["collections_response"])


def test_individuals_no_query(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_individuals(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    response = client.get("/individuals")
    assert response.status_code == 200
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["count_response"])


def test_individuals_no_query_project_scoped(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_individuals_scoped(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1)
    response = client.get(f"/{PROJECT_1}/individuals")
    assert response.status_code == 200
    validate_response(response.get_json(), RESPONSE_SPEC_FILENAMES["count_response"])


# --------------------------------------------------------
# query /individuals
# --------------------------------------------------------


def test_individuals_query_all_permissions(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    data = response.get_json()

    # waiting for fixes to beacon spec before we do any json verification here
    # https://github.com/ga4gh-beacon/beacon-v2/issues/176
    # https://github.com/ga4gh-beacon/beacon-v2/pull/107

    # for now just check that response makes sense
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_full_record_query_all_permissions(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_for_handover_files(app_config, aio)
    mock_katsu_private_search_for_phenopackets(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    mock_drs_queries(app_config, aio)
    response = client.post("/individuals", json=BEACON_FULL_RECORD_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert "resultsHandovers" in data["response"]["resultSets"][PROJECT_2_DATASET]
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_full_record_query_all_permissions_except_download(app_config, client, aio):
    mock_permissions_all_except_download(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_for_phenopackets(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    mock_drs_queries(app_config, aio)
    response = client.post("/individuals", json=BEACON_FULL_RECORD_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert "resultsHandovers" not in data["response"]["resultSets"][PROJECT_2_DATASET]
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_boolean_query(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_for_phenopackets(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    mock_drs_queries(app_config, aio)
    response = client.post("/individuals", json=BEACON_BOOL_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["exists"] == True


def test_individuals_query_project_scoped(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_PROJECT_SCOPED)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_PROJECT_SCOPED)
    mock_katsu_private_search_query_scoped(app_config, aio, project_id=PROJECT_1)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_query_dataset_scoped(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_DATASET_SCOPED)
    mock_katsu_private_search_query_scoped(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=DATASET_SCOPED_BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_phenopacket_query_no_katsu_results(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_private_search_query_no_results(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_PHENOPACKET_QUERY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 0


def test_individuals_query_bad_katsu_private_search_response(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_error_response(app_config, aio)
    mock_katsu_private_search_for_handover_files(app_config, aio)
    mock_katsu_private_search_for_phenopackets(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_PHENOPACKET_QUERY)
    assert response.status_code == 500


def test_individuals_query_scoped_too_many_datasets(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=BEACON_TOO_MANY_DATASETS)
    assert response.status_code == 400


def test_individuals_query_mismatched_scope(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules_mismatched_scope(app_config, aio)
    response = client.post(f"/{PROJECT_2}/individuals", json=DATASET_SCOPED_BEACON_REQUEST_BODY)

    # currently katsu 404s are obscured
    assert response.status_code == 500


def test_individuals_count_query_no_permissions(app_config, client, aio):
    mock_permissions_none(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)

    # expect permissions error
    assert response.status_code == 403


def test_individuals_full_record_query_no_permissions(app_config, client, aio):
    mock_permissions_none(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_FULL_RECORD_REQUEST_BODY)

    # expect permissions error
    assert response.status_code == 403


def test_individuals_bool_query_no_permissions(app_config, client, aio):
    mock_permissions_none(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_BOOL_REQUEST_BODY)

    # expect permissions error
    assert response.status_code == 403


def test_individuals_by_id_query_wrong_permissions(app_config, client, aio):
    mock_permissions_project_counts(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.get("/individuals/abc123")

    # expect permissions error
    assert response.status_code == 403


def test_individuals_query_bad_discovery_config_field(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_bad_discovery_key_response(app_config, aio, KATSU_BAD_FIELD_QUERY_PARAM)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_BAD_CONFIG_FIELD_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 400
    assert InvalidFilterError.BEACON_UNSUPPORTED_FILTER_MESSAGE in data["error"]["errorMessage"]


def test_individuals_query_good_config_field_but_unknown_value(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_bad_discovery_value_response(app_config, aio, KATSU_BAD_VALUE_QUERY_PARAM)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_BAD_CONFIG_VALUE_REQUEST_BODY)
    data = response.get_json()
    assert InvalidFilterError.BEACON_UNSUPPORTED_FILTER_MESSAGE in data["error"]["errorMessage"]
    assert response.status_code == 400


def test_individuals_query_generic_katsu_bad_request_response(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_generic_bad_request_response(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 500


def test_too_many_filters(app_config, client, aio):
    mock_permissions_project_counts(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    response = client.post("/individuals", json=BEACON_TOO_MANY_FILTERS_REQUEST)
    data = response.get_json()
    assert response.status_code == 400
    assert "too many filters in request" in data["error"]["errorMessage"]


def test_phenopacket_filter_without_permission(app_config, client, aio):
    mock_permissions_project_counts(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    response = client.post("/individuals", json=BEACON_PHENOPACKETS_FILTER_REQUEST)
    data = response.get_json()
    assert response.status_code == 400
    assert "insufficient permissions for this request" in data["error"]["errorMessage"]


# --------------------------------------------------------
# query /individuals scoped
# --------------------------------------------------------


def test_individuals_query_project_with_dataset_permissions(app_config, client, aio):
    mock_permissions_dataset_counts_for_non_dataset_resource(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1)
    response = client.post(f"/{PROJECT_1}/individuals", json=BEACON_REQUEST_BODY)  # url
    data = response.get_json()

    # expect permissions error
    assert response.status_code == 403


def test_individuals_query_dataset_with_dataset_permissions(app_config, client, aio):
    mock_permissions_dataset_counts_for_dataset_resource(app_config, aio)
    mock_katsu_public_rules(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_DATASET_SCOPED)
    mock_katsu_private_search_query_scoped(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    ids = katsu_private_search_response["results"][PROJECT_2_DATASET]["matches"][:9]
    mock_katsu_private_search_matches(
        app_config, aio, {PROJECT_1_DATASET: ids}, query=f"?project={PROJECT_1}&dataset={PROJECT_1_DATASET}"
    )
    mock_katsu_private_search_overview(app_config, aio, query=f"?project={PROJECT_1}&dataset={PROJECT_1_DATASET}")
    mock_gohan_query(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=DATASET_SCOPED_BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 9


def test_individuals_query_counts_rounded_by_discovery_config(app_config, client, aio):
    # counts-only permissions: threshold 5, rounding 5 from this project's discovery config
    mock_permissions_dataset_counts_for_dataset_resource(app_config, aio)
    mock_katsu_public_rules(
        app_config,
        aio,
        project_id=PROJECT_1,
        dataset_id=PROJECT_1_DATASET,
        rules=katsu_public_rules_with_rounding_response,
    )
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_DATASET_SCOPED)
    mock_katsu_private_search_query_scoped(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    ids = katsu_private_search_response["results"][PROJECT_2_DATASET]["matches"][:9]
    mock_katsu_private_search_matches(
        app_config, aio, {PROJECT_1_DATASET: ids}, query=f"?project={PROJECT_1}&dataset={PROJECT_1_DATASET}"
    )
    mock_katsu_private_search_overview(app_config, aio, query=f"?project={PROJECT_1}&dataset={PROJECT_1_DATASET}")
    mock_gohan_query(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=DATASET_SCOPED_BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200

    # 9 -> 10
    assert data["responseSummary"]["numTotalResults"] == 10

    # summary stats: each count and each bin rounded separately, sub-threshold bins removed
    stats = data["info"]["bento"]
    assert stats["biosamples"]["count"] == 15  # 13
    assert stats["biosamples"]["sampled_tissue"] == [{"label": "blood", "value": 10}]  # 9
    assert stats["experiments"]["count"] == 10  # 12
    assert stats["experiments"]["experiment_type"] == [{"label": "WGS", "value": 10}]  # 9; 1 and 2 censored


def test_individuals_query_full_permissions_not_rounded(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(
        app_config,
        aio,
        project_id=PROJECT_1,
        dataset_id=PROJECT_1_DATASET,
        rules=katsu_public_rules_with_rounding_response,
    )
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS_DATASET_SCOPED)
    mock_katsu_private_search_query_scoped(app_config, aio, project_id=PROJECT_1, dataset_id=PROJECT_1_DATASET)
    mock_katsu_private_search_overview(app_config, aio)
    mock_gohan_query(app_config, aio)
    response = client.post(f"/{PROJECT_1}/individuals", json=DATASET_SCOPED_BEACON_REQUEST_BODY)
    data = response.get_json()
    assert response.status_code == 200
    assert data["responseSummary"]["numTotalResults"] == 9
    assert data["info"]["bento"]["biosamples"]["count"] == 13


# --------------------------------------------------------
# counts aggregated over datasets
# --------------------------------------------------------

PERMISSIONS_INSTANCE_COUNTS = [False, False, True, True, True, True]


def mock_permissions_instance_counts(app_config, aio):
    mock_retrieve_token(app_config, aio)
    aio.post(app_config["AUTHZ_URL"] + "/policy/evaluate", payload={"result": [PERMISSIONS_INSTANCE_COUNTS]})


def individual_ids(prefix, n):
    return [f"{prefix}-{i}" for i in range(n)]


def test_individuals_query_rounds_each_dataset_then_adds(app_config, client, aio):
    mock_permissions_instance_counts(app_config, aio)
    mock_two_datasets_with_different_rules(app_config, aio)
    ids_1, ids_2 = individual_ids("a", 13), individual_ids("b", 13)
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_BEACON_SEARCH"] + "?" + KATSU_QUERY_PARAMS
    aio.get(url, payload={"count": 26, "matches": ids_1 + ids_2})
    mock_katsu_private_search_matches(app_config, aio, {PROJECT_1_DATASET: ids_1, PROJECT_2_DATASET: ids_2})
    for project, dataset in ((PROJECT_1, PROJECT_1_DATASET), (PROJECT_2, PROJECT_2_DATASET)):
        mock_katsu_private_search_overview(app_config, aio, query=f"?project={project}&dataset={dataset}")
    request_body = deepcopy(BEACON_REQUEST_BODY)
    request_body["query"]["requestParameters"] = {}
    response = client.post("/individuals", json=request_body)
    data = response.get_json()
    assert response.status_code == 200

    # 13 -> 15 and 13 -> 10
    assert data["responseSummary"]["numTotalResults"] == 25

    # each dataset: biosamples 13, blood 9
    stats = data["info"]["bento"]
    assert stats["biosamples"]["count"] == 15 + 10
    assert stats["biosamples"]["sampled_tissue"] == [{"label": "blood", "value": 10 + 10}]


def test_individuals_no_query_rounds_each_dataset_then_adds(app_config, client, aio):
    mock_permissions_instance_counts(app_config, aio)
    mock_two_datasets_with_different_rules(app_config, aio)
    # the third dataset is below its threshold, so adds nothing
    for project, dataset, count in (
        (PROJECT_1, PROJECT_1_DATASET, 13),
        (PROJECT_2, PROJECT_2_DATASET, 13),
        (PROJECT_2, PROJECT_2_DATASET_2, 3),
    ):
        url = app_config["KATSU_BASE_URL"] + app_config["KATSU_INDIVIDUALS_ENDPOINT"]
        aio.get(url + f"?page_size=1&project={project}&dataset={dataset}", payload={"count": count})
    response = client.get("/individuals")
    assert response.status_code == 200
    assert response.get_json()["responseSummary"]["numTotalResults"] == 25


def mock_dataset_rules_failing(app_config, aio, failing_datasets):
    # instance rules, then rules for each dataset, rounding to 5, except those failing:
    # one fails with a katsu error, the others answer with no threshold
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_dataset_list(app_config, aio)
    datasets = ((PROJECT_1, PROJECT_1_DATASET), (PROJECT_2, PROJECT_2_DATASET), (PROJECT_2, PROJECT_2_DATASET_2))
    for i, (project, dataset) in enumerate(datasets):
        url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PUBLIC_RULES"] + f"?dataset={dataset}&project={project}"
        if dataset not in failing_datasets:
            aio.get(url, payload=katsu_public_rules_with_rounding_response)
        elif i % 2 == 0:
            mock_service_down_response(aio, "GET", url)
        else:
            aio.get(url, payload={"max_query_parameters": 2})


def test_individuals_no_query_censors_datasets_with_unreadable_rules(app_config, client, aio):
    mock_permissions_instance_counts(app_config, aio)
    mock_dataset_rules_failing(app_config, aio, failing_datasets={PROJECT_2_DATASET, PROJECT_2_DATASET_2})
    # only the dataset with readable rules is counted
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_INDIVIDUALS_ENDPOINT"]
    aio.get(url + f"?page_size=1&project={PROJECT_1}&dataset={PROJECT_1_DATASET}", payload={"count": 13})
    response = client.get("/individuals")
    assert response.status_code == 200
    # 13 -> 15, the other datasets add nothing
    assert response.get_json()["responseSummary"]["numTotalResults"] == 15


def test_individuals_no_query_errors_when_no_dataset_rules_readable(app_config, client, aio):
    mock_permissions_instance_counts(app_config, aio)
    mock_dataset_rules_failing(
        app_config, aio, failing_datasets={PROJECT_1_DATASET, PROJECT_2_DATASET, PROJECT_2_DATASET_2}
    )
    response = client.get("/individuals")
    # an error, not a censored "no results"
    assert response.status_code == 500


@pytest.mark.parametrize("totals, expected", [({"s1": 13, "s2": 13}, 26), ({"s1": 2, "s2": 3}, 0)])
def test_variants_threshold_on_total_without_rounding(app_config, client, aio, totals, expected):
    mock_permissions_instance_counts(app_config, aio)
    mock_katsu_public_rules(app_config, aio, rules=katsu_public_rules_with_rounding_response)
    aio.get(app_config["GOHAN_BASE_URL"] + app_config["GOHAN_OVERVIEW_ENDPOINT"], payload={"sampleIDs": totals})
    response = client.get("/g_variants")
    assert response.status_code == 200
    assert response.get_json()["responseSummary"]["numTotalResults"] == expected


# --------------------------------------------------------
# handle service errors
# --------------------------------------------------------


def test_katsu_non_json_response_from_get(app_config, client, aio):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PROJECTS_ENDPOINT"] + "?format=phenopackets"
    mock_service_down_response(aio, "GET", url)
    service_info_response = client.get("/service-info")
    assert service_info_response.status_code == 500


def test_katsu_non_json_response_from_post(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_gohan_query(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    mock_service_down_response(aio, "POST", url)
    query_response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    assert query_response.status_code == 500


def test_gohan_down_response(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    url = app_config["GOHAN_BASE_URL"] + app_config["GOHAN_SEARCH_ENDPOINT"] + "?" + GOHAN_QUERY_PARAMS
    mock_service_down_response(aio, "GET", url)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    assert response.status_code == 500


def test_katsu_get_client_error(app_config, client, aio):
    url = app_config["KATSU_BASE_URL"] + app_config["KATSU_PROJECTS_ENDPOINT"] + "?format=phenopackets"
    mock_service_client_error(aio, "GET", url)
    response = client.get("/service-info")
    assert response.status_code == 500


def test_katsu_post_client_error(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_gohan_query(app_config, aio)
    katsu_private_search_url = app_config["KATSU_BASE_URL"] + app_config["KATSU_SEARCH_ENDPOINT"]
    mock_service_client_error(aio, "POST", katsu_private_search_url)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    assert response.status_code == 500


def test_individuals_query_gohan_client_error(app_config, client, aio):
    mock_permissions_all(app_config, aio)
    mock_katsu_public_rules(app_config, aio)
    mock_katsu_public_search_query(app_config, aio, KATSU_QUERY_PARAMS)
    mock_katsu_private_search_query(app_config, aio)
    mock_katsu_private_search_overview(app_config, aio)
    url = app_config["GOHAN_BASE_URL"] + app_config["GOHAN_SEARCH_ENDPOINT"] + "?" + GOHAN_QUERY_PARAMS
    mock_service_client_error(aio, "GET", url)
    response = client.post("/individuals", json=BEACON_REQUEST_BODY)
    assert response.status_code == 500


# --------------------------------------------------------
# swagger ui / openapi spec
# --------------------------------------------------------


def test_swagger_ui(client):
    response = client.get("/docs/")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "text/html" in response.content_type
    assert f"<title>Beacon - Swagger Docs</title>" in html


def test_openapi_spec(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.get_json()
    assert spec["servers"] == [{"url": "https://test.local/api/beacon"}]
    assert "BeaconRequestBody" in spec["components"]["schemas"]
    # scoped duplicates of each route are filtered out
    assert not any("{project_id}" in path for path in spec["paths"])


def test_swagger_ui_static_assets(client):
    response = client.get("/flasgger_static/swagger-ui-bundle.js")
    assert response.status_code == 200


# --------------------------------------------------------
# requests through the gateway (path prefix stripped, reported in X-Forwarded-Prefix)
# --------------------------------------------------------

GATEWAY_HEADERS = {"X-Forwarded-Prefix": "/api/beacon"}


def test_swagger_ui_links_behind_gateway(client, aio):
    html = client.get("/docs/", headers=GATEWAY_HEADERS).get_data(as_text=True)
    assert '"/api/beacon/flasgger_static/swagger-ui-bundle.js"' in html
    assert '"/api/beacon/openapi.json"' in html


def test_swagger_ui_links_without_gateway(client, aio):
    # direct (internal) requests keep unprefixed links
    html = client.get("/docs/").get_data(as_text=True)
    assert '"/flasgger_static/swagger-ui-bundle.js"' in html
    assert '"/openapi.json"' in html

