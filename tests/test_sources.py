import json
import os
import socket
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

from job_search.core import job_fingerprint
from job_search.sources import adzuna, arbeitnow, ashby, collect, fallback_source_config, greenhouse, himalayas, jooble, lever, prefer_source_job, remotive, remoteok, themuse, validate_source_config, workday, yello

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "sources.json").read_text(encoding="utf-8"))


class SourceParserTests(unittest.TestCase):
    def test_yello_parses_search_results_and_detail(self):
        payload = {"html": '<a href="/jobs/token?job_board_id=board">Operations Analyst</a><span>REQ-1</span>', "count_on_page": 1}
        with patch("job_search.sources.get_json", return_value=payload), patch("job_search.sources.urlopen") as urlopen:
            response = type("Response", (), {"__enter__": lambda self: self, "__exit__": lambda *args: None, "read": lambda self: b"<html>Responsibilities: operational reporting</html>"})()
            urlopen.return_value = response
            jobs = yello({"id": "yello/ey", "board_id": "board", "employer_name": "EY", "source_type": "direct_employer", "source_priority": 100, "max_pages": 1})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].id, "yello:board:REQ-1")
        self.assertIn("operational reporting", jobs[0].description)
    def test_workday_parses_bounded_public_postings(self):
        payloads = [
            {"jobPostings": [{"title": "Business Operations Analyst", "locationsText": "Hyderabad, India", "externalPath": "/job/Hyderabad/Business-Operations-Analyst_JR123", "bulletFields": ["JR123"], "postedOn": "Posted 2 days ago", "jobDescription": "Maintain operational reporting."}]},
            {"jobPostings": []},
        ]
        with patch("job_search.sources.urlopen") as urlopen:
            class Response:
                def __init__(self, payload): self.payload = payload
                def __enter__(self): return self
                def __exit__(self, *args): return None
                def read(self): return json.dumps(self.payload).encode("utf-8")
            responses = [Response(payload) for payload in payloads]
            urlopen.side_effect = responses
            jobs = workday({"id": "workday/example", "tenant": "example", "board_id": "example", "site_id": "Example_Careers", "employer_name": "Example", "source_type": "direct_employer", "source_priority": 100, "max_pages": 2})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].id, "workday:example:JR123")
        self.assertEqual(jobs[0].url, "https://example.wd5.myworkdayjobs.com/job/Hyderabad/Business-Operations-Analyst_JR123")
        self.assertEqual(urlopen.call_count, 1)
    def test_all_supported_source_fixtures_parse(self):
        cases = [(greenhouse,"board","greenhouse"),(lever,"board","lever"),(ashby,"board","ashby"),(remoteok,"public","remoteok"),(remotive,"public","remotive"),(arbeitnow,"public","arbeitnow"),(himalayas,"public","himalayas"),(themuse,"public","themuse")]
        for handler, identifier, fixture in cases:
            with self.subTest(source=fixture), patch("job_search.sources.get_json", return_value=FIXTURES[fixture]):
                job = handler(identifier)[0]
                self.assertTrue(job.company)
                self.assertTrue(job.published_at)

    def test_direct_board_uses_canonical_employer_not_slug(self):
        metadata = {"board_id":"remotecom","employer_name":"Remote","source_type":"direct_employer"}
        with patch("job_search.sources.get_json", return_value=FIXTURES["greenhouse"]):
            job = greenhouse(metadata)[0]
        self.assertEqual(job.company, "Remote")
        self.assertEqual(job.ats_board_id, "remotecom")
        self.assertEqual(job.source_type, "direct_employer")

    def test_lever_retains_all_material_content_sections(self):
        with patch("job_search.sources.get_json", return_value=FIXTURES["lever"]):
            job = lever({"board_id":"board","employer_name":"Direct Employer","source_type":"direct_employer"})[0]
        self.assertIn("Responsibilities", job.description)
        self.assertIn("Maintain CRM data quality", job.description)
        self.assertIn("Required qualifications", job.description)
        self.assertIn("Experience using Salesforce", job.description)
        self.assertIn("Preferred qualifications", job.description)
        self.assertIn("HubSpot data-maintenance", job.description)
        self.assertEqual(job.location, "Bengaluru, India")
        self.assertEqual(job.workplace, "remote")

    def test_jobgether_preserves_advertised_employer_and_provider(self):
        with patch("job_search.sources.get_json", return_value=FIXTURES["lever"]):
            job = lever({"board_id":"jobgether","provider_name":"Jobgether","source_type":"aggregator","source_priority":25})[0]
        self.assertEqual(job.company, "Example Hiring Company")
        self.assertEqual(job.canonical_employer, "Example Hiring Company")
        self.assertEqual(job.source, "Jobgether")
        self.assertEqual(job.ats_board_id, "jobgether")

    def test_jobgether_can_preserve_employer_advertised_in_posting_text(self):
        payload = [{**FIXTURES["lever"][0], "companyName":"", "descriptionPlain":"This position is posted on behalf of Acme Research. The role supports operations."}]
        with patch("job_search.sources.get_json", return_value=payload):
            job = lever({"board_id":"jobgether","provider_name":"Jobgether","source_type":"aggregator"})[0]
        self.assertEqual(job.company, "Acme Research")
        self.assertEqual(job.source, "Jobgether")

    def test_aggregator_compensation_provenance(self):
        with patch.dict(os.environ,{"ADZUNA_APP_ID":"id","ADZUNA_APP_KEY":"key"}), patch("job_search.sources.get_json",return_value=FIXTURES["adzuna"]):
            job = adzuna({"queries":["operations analyst"]})[0]
        self.assertEqual(job.compensation_source,"aggregator_estimate")
        self.assertEqual(job.description_provenance,"aggregator_excerpt")

    def test_jooble_fixture_parses_without_exposing_credentials(self):
        with patch.dict(os.environ,{"JOOBLE_API_KEY":"test-only"}), patch("job_search.sources.post_json",return_value=FIXTURES["jooble"]):
            job=jooble({"queries":["operations analyst"]})[0]
        self.assertEqual(job.company,"Example Jooble")
        self.assertEqual(job.compensation_source,"aggregator_estimate")
        self.assertNotIn("test-only",job.url)

    def test_structured_source_config_validates(self):
        config=json.loads((Path(__file__).parents[1]/"config"/"sources.json").read_text(encoding="utf-8"))
        validate_source_config(config)

    def test_missing_credentials_and_empty_results_are_distinct(self):
        config={"schema_version":2,"queries":{"career_targets":["operations analyst"]},"sources":[{"id":"adzuna/public","type":"adzuna","enabled":True,"source_type":"aggregator","query_group":"career_targets","required_env":["ADZUNA_APP_ID","ADZUNA_APP_KEY"]},{"id":"remoteok/public","type":"remoteok","enabled":True,"source_type":"job_board"}]}
        with patch.dict(os.environ,{},clear=True), patch("job_search.sources.get_json",return_value=[]):
            jobs, errors, diagnostics=collect(config,include_diagnostics=True)
        statuses={d.source_id:d.status for d in diagnostics}
        self.assertEqual(statuses["adzuna/public"],"missing_credential")
        self.assertEqual(statuses["remoteok/public"],"zero_results")
        self.assertFalse(errors)

    def test_malformed_and_partial_failures_are_diagnostic(self):
        config={"schema_version":2,"queries":{},"sources":[{"id":"good/public","type":"remoteok","enabled":True,"source_type":"job_board"},{"id":"bad/board","type":"greenhouse","enabled":True,"source_type":"direct_employer","board_id":"bad","employer_name":"Bad"}]}
        def response(url, **kwargs):
            if "greenhouse" in url: raise json.JSONDecodeError("malformed JSON", "", 0)
            return FIXTURES["remoteok"]
        with patch("job_search.sources.get_json",side_effect=response):
            jobs, errors, diagnostics=collect(config,include_diagnostics=True)
        self.assertTrue(jobs)
        self.assertTrue(errors)
        self.assertEqual({d.status for d in diagnostics},{"successful","malformed_response"})

    def test_changed_source_schema_is_not_zero_results(self):
        config={"schema_version":2,"queries":{},"sources":[{"id":"remoteok/public","type":"remoteok","enabled":True,"source_type":"job_board"}]}
        with patch("job_search.sources.get_json", return_value={"unexpected":"shape"}):
            jobs, errors, diagnostics=collect(config,include_diagnostics=True)
        self.assertFalse(jobs)
        self.assertTrue(errors)
        self.assertEqual(diagnostics[0].status,"schema_parser_error")

    def test_wrapped_timeout_is_classified_as_timeout(self):
        config={"schema_version":2,"queries":{},"sources":[{"id":"remoteok/public","type":"remoteok","enabled":True,"source_type":"job_board"}]}
        with patch("job_search.sources.get_json", side_effect=URLError(socket.timeout("secret-token"))):
            jobs, errors, diagnostics=collect(config,include_diagnostics=True)
        self.assertFalse(jobs)
        self.assertEqual(diagnostics[0].status,"timeout")
        self.assertEqual(diagnostics[0].reason,"request timed out")
        self.assertNotIn("secret-token", " ".join(errors) + diagnostics[0].reason)

    def test_public_diagnostics_redact_sensitive_request_text(self):
        config={"schema_version":2,"queries":{},"sources":[{"id":"remoteok/public","type":"remoteok","enabled":True,"source_type":"job_board"}]}
        sentinel="SENTINEL_SECRET_VALUE"
        with patch("job_search.sources.get_json", side_effect=URLError(f"https://example.test/jobs?api_key={sentinel}")):
            jobs, errors, diagnostics=collect(config,include_diagnostics=True)
        public_text=json.dumps({"errors":errors,"diagnostics":[d.to_dict() for d in diagnostics]})
        self.assertNotIn(sentinel,public_text)
        self.assertEqual(diagnostics[0].reason,"network request failed")

    def test_cross_source_identity_uses_canonical_employer(self):
        with patch("job_search.sources.get_json",return_value=FIXTURES["greenhouse"]):
            direct=greenhouse({"board_id":"remotecom","employer_name":"Remote","source_type":"direct_employer"})[0]
        duplicate=direct.__class__(**{**direct.to_dict(),"id":"aggregator:1","source":"Aggregator","source_type":"aggregator"})
        self.assertEqual(job_fingerprint(direct),job_fingerprint(duplicate))

    def test_direct_employer_duplicate_wins_and_keeps_fuller_description(self):
        with patch("job_search.sources.get_json",return_value=FIXTURES["greenhouse"]):
            direct=greenhouse({"board_id":"remotecom","employer_name":"Remote","source_type":"direct_employer","source_priority":100})[0]
        aggregator=direct.__class__(**{**direct.to_dict(),"id":"aggregator:1","source_type":"aggregator","source_priority":20,"description":"Thin excerpt","description_provenance":"aggregator_excerpt"})
        winner=prefer_source_job(aggregator,direct)
        self.assertEqual(winner.source_type,"direct_employer")
        self.assertGreater(len(winner.description),len(aggregator.description))

    def test_fallback_config_is_bounded_and_uses_distinct_diagnostics(self):
        config = {
            "schema_version": 2,
            "queries": {"career_targets": ["operations analyst"]},
            "fallback_discovery": {"max_queries_per_pass": 2},
            "sources": [
                {"id": "himalayas/public", "type": "himalayas", "enabled": True, "source_type": "job_board", "query_group": "career_targets"},
                {"id": "adzuna/india", "type": "adzuna", "enabled": True, "source_type": "aggregator", "query_group": "career_targets"},
            ],
        }
        fallback = fallback_source_config(config, {
            "name": "adjacent", "source_ids": ["himalayas/public"],
            "queries": ["crm data", "research coordinator", "ignored third query"],
        })
        self.assertEqual(fallback["queries"]["fallback"], ["crm data", "research coordinator"])
        self.assertEqual(len(fallback["sources"]), 1)
        self.assertEqual(fallback["sources"][0]["id"], "himalayas/public/fallback/adjacent")
        self.assertEqual(fallback["sources"][0]["query_group"], "fallback")


class HimalayasLocationTests(unittest.TestCase):
    def test_string_location_restrictions_are_preserved(self):
        payload={"jobs":[{**FIXTURES["himalayas"]["jobs"][0],"locationRestrictions":["United States"]}]}
        with patch("job_search.sources.get_json",return_value=payload): jobs=himalayas("public")
        self.assertTrue(all(job.location=="United States" for job in jobs))

    def test_missing_location_restrictions_are_not_called_worldwide(self):
        payload={"jobs":[{**FIXTURES["himalayas"]["jobs"][0],"locationRestrictions":[]}]}
        with patch("job_search.sources.get_json",return_value=payload): jobs=himalayas("public")
        self.assertTrue(all(job.location=="" for job in jobs))


if __name__ == "__main__": unittest.main()
