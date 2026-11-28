"""Check the local tutor with simulated model-provider HTTP traffic."""
import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import app
from accounts import COOKIE, TERMS, course_account, database
from lecture_code import find_code_example
import local_backend
from model_types import ModelReply
from slide_context import page_source, visual_inputs


def model_output(data):
    return {
        "status": "completed", "model": "gpt-6.2-sol",
        "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(data, ensure_ascii=False)},
        ]}],
    }


class AccountChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {"ZAJEL_DB": str(Path(folder.name) / "accounts.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.form = {
            "name": "Student Tester", "email": "student@example.test",
            "password": "example-password-42", "accepted": True, "version": TERMS["version"],
        }

    def test_registration_terms_and_server_side_access(self):
        self.assertEqual(self.client.get("/api/terms").json()["version"], TERMS["version"])
        self.assertEqual(self.client.get("/api/course").status_code, 401)
        self.assertEqual(self.client.get("/api/slides/ch02").status_code, 401)
        self.assertEqual(self.client.post("/api/chat", json={"message": "hi"}).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/signup", json={**self.form, "accepted": False}).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/signup", json={**self.form, "version": "older"}).status_code, 409)
        response = self.client.post("/api/auth/signup", json=self.form)
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["account"]["terms_accepted"])
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.assertIn("SameSite=strict", response.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/course").status_code, 200)
        self.assertEqual(self.client.get("/api/slides/ch02").status_code, 200)
        with patch("app.answer", return_value={"reply": "Hi!"}) as answer:
            self.client.post("/api/chat", json={"message": "hi", "student_id": "forged"}).raise_for_status()
            identity = answer.call_args.args[0]
        with database() as db:
            row = db.execute("SELECT * FROM account").fetchone()
            self.assertEqual(identity, f"account:{row['id']}")
            self.assertNotEqual(row["password_hash"], self.form["password"].encode())
            self.assertEqual(row["terms_version"], TERMS["version"])
            self.assertGreater(row["accepted_at"], 0)

    def test_signout_revokes_session_and_user_can_sign_back_in(self):
        self.client.post("/api/auth/signup", json=self.form).raise_for_status()
        old_cookie = self.client.cookies[COOKIE]
        self.client.post("/api/auth/signout", json={}).raise_for_status()
        self.client.cookies.set(COOKIE, old_cookie)
        self.assertEqual(self.client.get("/api/course").status_code, 401)
        self.client.cookies.clear()
        login = {"email": self.form["email"].upper(), "password": self.form["password"]}
        self.assertEqual(self.client.post("/api/auth/signin", json={**login, "password": "wrong"}).status_code, 401)
        self.assertTrue(self.client.post("/api/auth/signin", json=login).raise_for_status().json()["account"]["terms_accepted"])
        self.assertEqual(self.client.get("/api/course").status_code, 200)

    def test_new_terms_gate_existing_accounts_until_accepted(self):
        self.client.post("/api/auth/signup", json=self.form).raise_for_status()
        with patch.dict(TERMS, {"version": "new-version"}):
            self.assertFalse(self.client.get("/api/auth/me").json()["account"]["terms_accepted"])
            self.assertEqual(self.client.get("/api/course").json()["detail"]["code"], "terms_required")
            self.client.post("/api/auth/accept", json={"accepted": True, "version": "new-version"}).raise_for_status()
            self.assertEqual(self.client.get("/api/course").status_code, 200)


class AuthenticatedEngineChecks(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.account_id = "engine-test"
        app.dependency_overrides[course_account] = lambda: {"id": self.account_id}
        self.addCleanup(app.dependency_overrides.pop, course_account)


class TutorChecks(AuthenticatedEngineChecks):
    def setUp(self):
        super().setUp()
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = patch.dict(os.environ, {
            "AI_PROVIDER": "openai", "OPENAI_API_KEY": "mock-key", "OPENAI_MODEL": "gpt-6.2-sol",
            "ZAJEL_DB": str(Path(state.name) / "test.sqlite3"), "INSTRUCTOR_TOKEN": "demo-instructor",
        })
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.calls = []
        self.transport = httpx.Client(transport=httpx.MockTransport(self._upstream))
        self.addCleanup(self.transport.close)
        mock = patch("openai_backend.httpx.post", self.transport.post)
        mock.start()
        self.addCleanup(mock.stop)
        self.headers = {"X-Instructor-Token": "demo-instructor"}

    def _upstream(self, request):
        self.assertEqual(request.url, httpx.URL("https://api.openai.com/v1/responses"))
        self.assertEqual(request.headers["Authorization"], "Bearer mock-key")
        payload = json.loads(request.content)
        self.assertIs(payload["store"], False)
        specification = payload["text"]["format"]
        self.assertEqual(specification["type"], "json_schema")
        self.assertIs(specification["strict"], True)
        content = payload["input"][0]["content"]
        context = json.loads(content[0]["text"])
        name = specification["name"]
        self.calls.append((name, context, content[1:]))
        if name == "connection_check":
            return httpx.Response(200, json=model_output({"ready": True}))
        if name == "homework_review":
            return httpx.Response(200, json=model_output({"allow": "unsafe" not in context["reply"]}))
        if name == "homework_tutor":
            self.assertNotIn("private_reference", context)
            reply = " unsafe response" if context["question"] == "test rejected output" else (
                "Picture the list from the current pointer. What should your function check first?"
            )
            return httpx.Response(200, json=model_output({"answer": reply}))
        question = context["question"]
        if name == "course_review":
            return httpx.Response(200, json=model_output({
                "supported": question != "Explain polymorphism using linked lists",
            }))
        self.assertEqual(name, "course_tutor")
        if question == "Explain memoization using Fibonacci":
            self.assertTrue(context["lecture_passages"])
            return httpx.Response(200, json=model_output({
                "decision": "insufficient", "answer": "", "source_ids": [],
            }))
        if question == "Explain PDF page 1":
            return httpx.Response(200, json=model_output({
                "decision": "clarify", "answer": "", "source_ids": [],
            }))
        answer = {
            "What is the head of a linked list?": "Think of head as the entry point to the chain.",
            "Show me another example": "For 7 → 9, the head points to the node storing 7.",
            "Explain polymorphism using linked lists": "Virtual dispatch chooses the derived implementation.",
        }.get(question, "This explanation is generated from the question and the supplied context.")
        if question == "اشرح ما هو رأس القائمة المرتبطة":
            answer = "الرأس يشير إلى أول عقدة في القائمة."
        ids = [item["id"] for item in context["lecture_passages"][:1]]
        if question == "What is the head of a linked list? Include a bogus citation.":
            ids.append("invented")
        return httpx.Response(200, json=model_output({
            "decision": "answer", "answer": answer, "source_ids": ids,
        }))

    def chat(self, message, **kwargs):
        return self.client.post("/api/chat", json={"message": message, **kwargs})

    def ask(self, message, **kwargs):
        return self.chat(message, **kwargs).raise_for_status().json()

    def test_missing_key_blocks_chat_and_connection_check(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            self.assertFalse(self.client.get("/api/health").json()["model_configured"])
            for response in (self.chat("What is the head of a linked list?"), self.client.post("/api/model/check")):
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["detail"]["code"], "missing_api_key")
            self.assertEqual(self.calls, [])

    def test_connection_check_runs_generation(self):
        response = self.client.post("/api/model/check").raise_for_status().json()
        self.assertEqual(response, {"status": "connected", "model": "gpt-6.2-sol"})
        self.assertEqual(self.calls[-1][0], "connection_check")

    def test_slides_serve_original_files(self):
        documents = self.client.get("/api/course").json()["documents"]
        self.assertEqual([item["pages"] for item in documents], [21, 61])
        for item in documents:
            served = self.client.get(item["url"]).raise_for_status()
            self.assertEqual(served.headers["content-type"], "application/pdf")
            self.assertEqual(served.content, (Path(__file__).parent / "slides" / item["filename"]).read_bytes())

    def test_model_writes_lecture_based_reply(self):
        result = self.ask("What is the head of a linked list?")
        self.assertEqual(result["reply"], "Think of head as the entry point to the chain.")
        self.assertEqual(result["sources"][0]["url"], "/api/slides/ch02#page=4")
        self.assertTrue(result["model_used"])
        self.assertEqual([call[0] for call in self.calls], ["course_tutor", "course_review"])
        self.assertIn("address of the first node", self.calls[-1][1]["lecture_passages"][0]["text"])

    def test_first_chapter_reaches_model(self):
        result = self.ask("What is Big-O notation?")
        self.assertEqual(result["sources"][0]["url"], "/api/slides/ch01#page=13")

    def test_linked_list_overview_uses_the_definition_in_chapter_two(self):
        for question in ("linked list", "What is a linked list?", "اشرح القائمة المرتبطة"):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertFalse(result["model_used"])
                self.assertIn("head", result["reply"])
                self.assertEqual([source["url"] for source in result["sources"]], ["/api/slides/ch02#page=4"])
        self.assertEqual(self.calls, [])

    def test_greetings_are_answered_without_lecture_search_or_model(self):
        for question, expected in (("hi", "Hi!"), ("Hello there!", "Hi!"), ("السلام عليكم", "مرحبًا")):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertEqual(result["route"], "greeting")
                self.assertIn(expected, result["reply"])
                self.assertEqual(result["sources"], [])
                self.assertFalse(result["model_used"])
        result = self.ask("Hi!", activity="homework")
        self.assertEqual(result["route"], "greeting")
        self.assertEqual(result["disclosure_count"], 0)
        self.assertEqual(self.calls, [])

    def test_recursion_overview_is_answered_from_the_selected_lecture(self):
        for question in ("explain recursion", "explain recrusion", "Teach me recursion", "اشرح الاستدعاء الذاتي"):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertEqual(result["basis"], "slides")
                self.assertIn("factorial(0)", result["reply"])
                self.assertEqual([s["url"] for s in result["sources"]], [
                    "/api/slides/ch01#page=15", "/api/slides/ch01#page=16",
                ])
        arabic = result["reply"]
        self.assertIn("الحالة الأساسية", arabic)
        for result in (
            self.ask("explain recursion", document="ch02"),
            self.ask("explain recursion in Chapter 2"),
        ):
            self.assertIn("print_list(head->next)", result["reply"])
            self.assertEqual([s["url"] for s in result["sources"]], ["/api/slides/ch02#page=29"])
        self.assertEqual(self.calls, [])

    def test_grounding_context_keeps_all_fragments_of_the_cited_page(self):
        self.ask("Explain recursion and its base case")
        _, context, _ = self.calls[-2]
        page = next(passage for passage in context["lecture_passages"] if passage["id"].startswith("ch01-15-"))
        self.assertIn("Process of solving a problem", page["text"])
        self.assertIn("Base case (anchor)", page["text"])

    def test_follows_previous_question_and_model_answer(self):
        self.ask("What is the head of a linked list?", session_id="same")
        self.ask("hi", session_id="same")
        reply = self.ask("Show me another example", session_id="same")
        prior = self.calls[-2][1]["conversation"]
        self.assertEqual(len(prior), 1)
        self.assertEqual(prior[0]["reply"], "Think of head as the entry point to the chain.")
        self.assertEqual(reply["sources"][0]["page"], 4)
        self.assertIn("7 → 9", reply["reply"])
        call_count = len(self.calls)
        self.assertEqual(self.ask("Show me another example", session_id="new")["route"], "clarification_needed")
        self.assertEqual(len(self.calls), call_count)

    def test_short_code_request_retains_topic_and_cites_the_lecture_example(self):
        self.ask("explain recursion", session_id="same")
        for _ in range(6):
            result = self.ask("code", session_id="same")
            self.assertEqual(result["route"], "lecture_sources")
            self.assertFalse(result["model_used"])
            self.assertIn("```cpp", result["reply"])
            source, = result["sources"]
            self.assertEqual(source["url"], "/api/slides/ch01#page=16")
            example = result["reply"].split("```cpp\n", 1)[1].split("\n```", 1)[0]
            self.assertTrue(example.startswith("int RecFact(int num)"))
            self.assertIn(example, source["text"])
        self.assertEqual(self.ask("code", session_id="new")["route"], "clarification_needed")
        self.assertEqual(self.calls, [])

    def test_linked_list_code_works_as_a_follow_up_or_a_new_question(self):
        for provider in ("local", "gemini", "openai"):
            with self.subTest(provider=provider), patch.dict(os.environ, {"AI_PROVIDER": provider}), patch(
                "engine.generate", side_effect=AssertionError("Published code should not need a model")
            ):
                self.ask("linked list", session_id=f"overview-{provider}")
                follow_up = self.ask("code", session_id=f"overview-{provider}")
                explicit = self.ask("linked list code", session_id=f"fresh-{provider}")
                self.assertEqual(follow_up["reply"], explicit["reply"])
                for answer in (follow_up, explicit):
                    self.assertEqual(answer["route"], "lecture_sources")
                    self.assertFalse(answer["model_used"])
                    code = answer["reply"].split("```cpp\n", 1)[1].split("\n```", 1)[0]
                    source, = answer["sources"]
                    self.assertEqual(source["document_id"], "ch02")
                    self.assertIn(source["page"], (5, 6))
                    self.assertRegex(code, r"\bstruct\s+\w+\s*\{")
                    self.assertIn("next", code)
                    self.assertIn(code, source["text"])

    def test_code_examples_can_span_consecutive_slides(self):
        for question, function, pages in (
            ("code for inserting a node", "add_node", (12, 13)),
            ("code for deleting a node", "delete_node", (16, 17)),
        ):
            with self.subTest(question=question):
                result = self.ask(question, document="ch02")
                self.assertEqual(result["route"], "lecture_sources")
                self.assertIn(function, result["reply"])
                self.assertEqual(tuple(item["page"] for item in result["sources"]), pages)
                self.assertTrue(all(item["document_id"] == "ch02" for item in result["sources"]))
        self.assertEqual(self.calls, [])

    def test_code_request_cannot_borrow_an_unrelated_lecture_example(self):
        for question, chapter in (
            ("hashing code using linked lists", None),
            ("code for dynamic programming using Fibonacci", None),
            ("hashing code on PDF page 6 of Chapter 2", None),
            ("linked list code", "ch01"),
        ):
            with self.subTest(question=question, chapter=chapter):
                result = self.ask(question, document=chapter)
                self.assertEqual(result["route"], "out_of_scope")
                self.assertEqual(result["sources"], [])
        self.assertEqual(self.calls, [])

    def test_code_request_respects_the_requested_language(self):
        result = self.ask("linked list code in Python")
        self.assertNotIn("```cpp", result["reply"])
        self.assertEqual(self.calls, [])

    def test_page_only_code_request_uses_the_requested_slide(self):
        result = self.ask("show code from PDF page 16 of Chapter 1")
        self.assertEqual(result["route"], "lecture_sources")
        source, = result["sources"]
        self.assertEqual(source["url"], "/api/slides/ch01#page=16")
        code = result["reply"].split("```cpp\n", 1)[1].split("\n```", 1)[0]
        self.assertIn(code, source["text"])
        self.assertEqual(self.calls, [])

    def test_code_lookup_uses_existing_lecture_examples_across_topics(self):
        for question, excerpt, source_url in (
            ("Fibonacci code", "FibNum", "/api/slides/ch01#page=17"),
            ("Tower of Hanoi code", "moveDisks", "/api/slides/ch01#page=21"),
            ("doubly linked list code", "previous", "/api/slides/ch02#page=25"),
        ):
            with self.subTest(question=question):
                result = self.ask(question)
                self.assertEqual(result["route"], "lecture_sources")
                self.assertIn(excerpt, result["reply"])
                self.assertIn("```cpp", result["reply"])
                self.assertIn(source_url, [item["url"] for item in result["sources"]])
        self.assertEqual(self.calls, [])

    def test_covered_topic_without_a_code_example_retains_lecture_references(self):
        result = self.ask("Big-O notation code")
        self.assertEqual(result["route"], "lecture_sources")
        self.assertNotIn("```", result["reply"])
        self.assertTrue(any(item["document_id"] == "ch01" and "big-o notation" in item["text"].lower()
                            for item in result["sources"]))
        self.assertEqual(self.calls, [])

    def test_short_code_request_cannot_continue_a_protected_exercise_as_course_content(self):
        self.ask("Please give a hint", activity="homework")
        result = self.ask("code")
        self.assertEqual(result["route"], "protected")
        self.assertEqual([call[0] for call in self.calls[-2:]], ["homework_tutor", "homework_review"])

    def test_short_code_request_can_use_the_published_function_during_an_outage(self):
        self.ask("explain recrusion")
        with patch("openai_backend.httpx.post", side_effect=AssertionError("Unexpected model call")):
            result = self.ask("code")
        self.assertEqual(result["route"], "lecture_sources")
        self.assertIn("int RecFact(int num)", result["reply"])
        self.assertIn("```cpp", result["reply"])
        self.assertEqual(result["sources"][0]["page"], 16)

    def test_course_draft_cannot_show_the_protected_assignment(self):
        draft = model_output({
            "decision": "answer",
            "answer": "Here is how to count matching nodes by checking the target value.",
            "source_ids": ["ch02-4-1"],
        })
        with patch("openai_backend.httpx.post", return_value=httpx.Response(200, json=draft)) as upstream:
            result = self.ask("What is the head of a linked list?")
        upstream.assert_called_once()
        self.assertEqual(result["route"], "out_of_scope")
        self.assertNotIn("count matching nodes", result["reply"])

    def test_other_student_does_not_inherit_conversation(self):
        self.account_id = "alpha"
        self.ask("What is the head of a linked list?")
        self.account_id = "beta"
        self.ask("What is the head of a linked list?")
        self.assertEqual(self.calls[-2][1]["conversation"], [])

    def test_uncovered_questions_return_a_local_scope_notice(self):
        for prompt in ("Explain polymorphism", "Show me the capital of France"):
            with self.subTest(prompt=prompt):
                result = self.ask(prompt)
                self.assertFalse(result["model_used"])
                self.assertEqual(result["basis"], "out_of_scope")
                self.assertEqual(result["sources"], [])
        self.assertEqual(self.calls, [])

    def test_passing_mention_does_not_support_a_lesson(self):
        for prompt in ("explain dp", "Explain dynamic programming using Fibonacci", "اشرح البرمجة الديناميكية"):
            with self.subTest(prompt=prompt):
                result = self.ask(prompt)
                self.assertEqual(result["route"], "out_of_scope")
                self.assertEqual(result["sources"], [])
        self.assertIn("المواد المتاحة", result["reply"])
        self.assertEqual(self.calls, [])

    def test_model_declines_when_passages_lack_the_requested_method(self):
        result = self.ask("Explain memoization using Fibonacci")
        self.assertEqual(result["route"], "out_of_scope")
        self.assertEqual([call[0] for call in self.calls], ["course_tutor"])

    def test_valid_but_irrelevant_citation_does_not_release_a_draft(self):
        result = self.ask("Explain polymorphism using linked lists")
        self.assertEqual(result["route"], "out_of_scope")
        self.assertEqual(result["sources"], [])
        self.assertNotIn("Virtual dispatch", result["reply"])
        self.assertEqual([call[0] for call in self.calls], ["course_tutor", "course_review"])
        reviewed = self.calls[-1][1]["lecture_passages"]
        self.assertEqual(len(reviewed), 1)
        self.assertEqual(len(self.calls[0][1]["lecture_passages"]), 3)
        self.assertEqual(reviewed[0], self.calls[0][1]["lecture_passages"][0])

    def test_unknown_citation_blocks_an_answer_even_with_another_valid_citation(self):
        result = self.ask("What is the head of a linked list? Include a bogus citation.")
        self.assertEqual(result["route"], "out_of_scope")
        self.assertEqual(result["sources"], [])
        self.assertEqual([call[0] for call in self.calls], ["course_tutor"])

    def test_ambiguous_page_asks_for_a_chapter(self):
        result = self.ask("Explain PDF page 1")
        self.assertEqual(result["route"], "clarification_needed")
        self.assertIn("chapter", result["reply"])
        self.assertEqual([call[0] for call in self.calls], ["course_tutor"])

    def test_arabic_output_round_trip(self):
        result = self.ask("اشرح ما هو رأس القائمة المرتبطة")
        self.assertIn("أول عقدة", result["reply"])

    def test_original_diagram_page_is_transmitted(self):
        result = self.ask("Explain PDF page 28 of Chapter 2")
        name, context, attachments = self.calls[-2]
        self.assertEqual(name, "course_tutor")
        self.assertEqual(context["lecture_passages"][0]["id"], "ch02-page-28")
        self.assertEqual(context["lecture_passages"][0]["text"], "")
        self.assertEqual(len(attachments), 1)
        attachment = attachments[0]
        self.assertEqual(attachment["type"], "input_file")
        data = base64.b64decode(attachment["file_data"].split(",", 1)[1])
        self.assertEqual(len(PdfReader(io.BytesIO(data)).pages), 1)
        self.assertEqual(result["sources"][0]["url"], "/api/slides/ch02#page=28")
        self.assertEqual(self.calls[-1][0], "course_review")
        self.assertEqual(self.calls[-1][2], attachments)

    def test_homework_reply_is_generated_and_reviewed(self):
        result = self.ask("Give me the code to count matching nodes", activity="homework")
        self.assertEqual([call[0] for call in self.calls], ["homework_tutor", "homework_review"])
        self.assertEqual(result["route"], "protected")
        self.assertIn("Picture the list", result["reply"])
        self.assertEqual(result["hint_level"], 1)
        self.assertEqual(result["disclosure_count"], 1)
        self.assertEqual(self.calls[-1][1]["reply"], result["reply"])

    def test_homework_disclosure_persists_into_new_chat(self):
        first = self.ask("Please give a hint", activity="homework", session_id="first")
        next_turn = self.ask("Give me the full code", session_id="second")
        self.assertEqual(next_turn["route"], "protected")
        self.assertEqual(next_turn["disclosure_count"], first["disclosure_count"])
        self.assertEqual(self.calls[-1][1]["prior_disclosures"], [first["reply"]])
        self.assertIn("Reveal no new hints", self.calls[-2][1]["permitted_goal"])
        regular = self.ask("code for inserting a node", session_id="second")
        self.assertEqual(regular["route"], "lecture_sources")
        self.assertIn("add_node", regular["reply"])

    def test_homework_rejection_does_not_add_turn_or_disclosure(self):
        response = self.chat("test rejected output", activity="homework")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "homework_review")
        result = self.ask("Please give a hint", activity="homework")
        self.assertEqual(self.calls[-2][1]["conversation"], [])
        self.assertEqual(result["disclosure_count"], 1)

    def test_instructor_demo_counts_without_api_calls(self):
        path = "/api/instructor/demo-evidence"
        self.assertEqual(self.client.post(path).status_code, 403)
        for _ in range(2):
            self.client.post(path, headers=self.headers).raise_for_status()
        result = self.client.get("/api/instructor/dashboard", headers=self.headers).json()
        self.assertEqual(result["evidence"][0]["students"], 5)
        self.assertEqual(self.calls, [])

    def test_homework_hint_cap(self):
        self.client.put("/api/instructor/policy", json={"max_hint": 1}, headers=self.headers).raise_for_status()
        result = self.ask("My attempt: if head == nullptr return 0", activity="homework")
        self.assertEqual(result["hint_level"], 1)
        self.assertEqual(result["stage"], 1)
        self.assertIn("Reveal no new hints", self.calls[-2][1]["permitted_goal"])

    def test_configuration_and_rate_limit_errors_surface(self):
        examples = [(401, "invalid_api_key", "invalid_api_key"), (429, "insufficient_quota", "openai_quota"),
                    (429, "rate_limit_exceeded", "openai_busy"), (404, "model_not_found", "model_access")]
        for status, provider_code, expected in examples:
            with self.subTest(provider_code=provider_code), patch(
                "openai_backend.httpx.post",
                return_value=httpx.Response(status, json={"error": {"code": provider_code, "message": "provider detail"}}),
            ):
                response = self.chat("What is the head of a linked list?")
                self.assertEqual(response.json()["detail"]["code"], expected)
                self.assertNotIn("reply", response.json())
                self.assertNotIn("provider detail", response.text)

    def test_timeout_can_return_a_lecture_excerpt_but_malformed_response_is_an_error(self):
        with patch("openai_backend.httpx.post", side_effect=httpx.ReadTimeout("slow")):
            result = self.ask("What is Big-O notation?")
            self.assertEqual(result["route"], "lecture_sources")
            self.assertFalse(result["model_used"])
            self.assertEqual(result["sources"][0]["url"], "/api/slides/ch01#page=13")
        with patch("openai_backend.httpx.post", return_value=httpx.Response(200, json={"status": "completed"})):
            self.assertEqual(self.chat("What is Big-O?").json()["detail"]["code"], "invalid_model_reply")

    def test_review_outage_returns_the_excerpt_without_showing_the_draft(self):
        draft = model_output({
            "decision": "answer", "answer": "This draft is waiting for review.", "source_ids": ["ch02-4-1"],
        })
        outage = httpx.Response(503, json={"error": {"code": "server_error"}})
        with patch("openai_backend.httpx.post", side_effect=[httpx.Response(200, json=draft), outage]):
            result = self.ask("What is the head of a linked list?")
        self.assertEqual(result["route"], "lecture_sources")
        self.assertNotIn("waiting for review", result["reply"])
        self.assertIn(result["sources"][0]["text"], result["reply"])

    def test_429_billing_errors_explain_the_account_limit(self):
        examples = [
            ("credit_balance_exhausted", "prepaid credits"),
            ("organization_usage_limit_exceeded", "API usage limit"),
            ("organization_spend_limit_exceeded", "organization reached"),
            ("project_spend_limit_exceeded", "project reached"),
        ]
        for code, expected in examples:
            with self.subTest(code=code), patch(
                "openai_backend.httpx.post",
                return_value=httpx.Response(
                    429, headers={"Retry-After": "10"},
                    json={"error": {"type": "insufficient_quota", "code": code}},
                ),
            ):
                response = self.client.post("/api/model/check")
                self.assertEqual(response.status_code, 503)
                detail = response.json()["detail"]
                self.assertEqual(detail["code"], "openai_quota")
                self.assertEqual(detail["provider_code"], code)
                self.assertIn(expected, detail["message"])
                self.assertNotIn("retry-after", response.headers)

    def test_429_quota_error_type_works_without_code(self):
        with patch("openai_backend.httpx.post", return_value=httpx.Response(
            429, json={"error": {"type": "insufficient_quota", "code": None}},
        )):
            response = self.chat("What is Big-O notation?")
        self.assertEqual(response.json()["detail"]["code"], "openai_quota")

    def test_429_transient_error_preserves_retry_after(self):
        with patch("openai_backend.httpx.post", return_value=httpx.Response(
            429, headers={"Retry-After": "12"}, json={"error": {"code": "slow_down"}},
        )):
            response = self.chat("What is Big-O notation?")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["retry-after"], "12")
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "openai_busy")
        self.assertIn("12 seconds", detail["message"])

    def test_unknown_429_does_not_claim_a_temporary_limit(self):
        with patch("openai_backend.httpx.post", return_value=httpx.Response(
            429, json={"error": {"code": "unrecognized_limit", "message": "private upstream detail"}},
        )):
            response = self.chat("What is Big-O notation?")
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "openai_limit_unknown")
        self.assertEqual(detail["provider_code"], "unrecognized_limit")
        self.assertNotIn("private upstream detail", response.text)


class LocalModelChecks(AuthenticatedEngineChecks):
    def test_code_lookup_can_use_a_newly_indexed_topic(self):
        code = (
            "void mergeSort(int* values, int length) {\n"
            "    if (length <= 1) return;\n"
            "    int middle = length / 2;\n"
            "    mergeSort(values, middle);\n"
            "    mergeSort(values + middle, length - middle);\n"
            "    mergeRanges(values, middle, length);\n"
            "}"
        )
        passage = {
            "id": "ch01-99-1", "document_id": "ch01", "page": 99,
            "heading": "Merge Sort", "title": "Chapter 1 · Introduction · PDF p. 99",
            "url": "/api/slides/ch01#page=99", "text": f"Merge Sort\n{code}",
        }
        self.assertEqual(find_code_example({"merge", "sort"}, [passage]), (code, [passage]))

    def test_local_model_abstention_preserves_a_matching_lecture_passage(self):
        def abstain(_prompt, _context, _fields, name, **_kwargs):
            if name == "extract_lecture_answer":
                return ModelReply({"answer": ""}, "local-test")
            if name == "course_tutor":
                return ModelReply({"decision": "insufficient", "answer": "", "source_ids": []}, "local-test")
            raise AssertionError(f"Unexpected model call {name}")

        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "AI_PROVIDER": "local", "ZAJEL_DB": str(Path(temp) / "local.sqlite3"),
        }), patch("engine.generate", side_effect=abstain):
            reply = TestClient(app).post("/api/chat", json={"message": "What is the head of a linked list?"})
        data = reply.raise_for_status().json()
        self.assertEqual(data["route"], "lecture_sources")
        self.assertIn("/api/slides/ch02#page=4", [item["url"] for item in data["sources"]])
        self.assertIn("address of the first node", data["reply"])

    def test_local_model_can_link_a_lecture_page_without_an_unverified_explanation(self):
        draft = ModelReply({"decision": "insufficient", "answer": "", "source_ids": []}, "local-test")
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "AI_PROVIDER": "local", "ZAJEL_DB": str(Path(temp) / "local.sqlite3"),
        }), patch("engine.generate", return_value=draft):
            reply = TestClient(app).post("/api/chat", json={"message": "Explain PDF page 28 of Chapter 2"})
        data = reply.raise_for_status().json()
        self.assertEqual(data["route"], "lecture_sources")
        self.assertEqual(data["sources"][0]["url"], "/api/slides/ch02#page=28")
        self.assertIn("verify an explanation", data["reply"])

    def test_local_model_quotation_is_checked_against_the_pdf_text(self):
        answer = "Head : A pointer that stores the address of the first node in the list"
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "AI_PROVIDER": "local", "ZAJEL_DB": str(Path(temp) / "local.sqlite3"),
        }), patch("engine.generate", return_value=ModelReply({"answer": answer}, "local-test")) as model:
            reply = TestClient(app).post("/api/chat", json={"message": "What is the head of a linked list?"})
        model.assert_called_once()
        data = reply.raise_for_status().json()
        self.assertEqual(data["reply"], answer)
        self.assertEqual(data["sources"][0]["url"], "/api/slides/ch02#page=4")
        self.assertTrue(data["model_used"])

    def test_local_schema_and_original_slide_image(self):
        def upstream(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:9099/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer local-token")
            payload = json.loads(request.content)
            schema = payload["response_format"]["json_schema"]
            self.assertEqual(schema["name"], "test_page")
            self.assertEqual(schema["schema"]["required"], ["answer"])
            text, label, image = payload["messages"][1]["content"]
            self.assertEqual(json.loads(text["text"])["question"], "Explain the slide")
            self.assertIn("ch02-page-28", label["text"])
            self.assertTrue(base64.b64decode(image["image_url"]["url"].split(",", 1)[1]).startswith(b"\xff\xd8"))
            return httpx.Response(200, json={"choices": [{
                "finish_reason": "stop", "message": {"content": '{"answer":"The lecture diagram."}'},
            }]})

        transport = httpx.Client(transport=httpx.MockTransport(upstream))
        with patch(
            "local_backend._start", return_value=("http://127.0.0.1:9099", "local-token")
        ), patch("local_backend.httpx.Client", return_value=transport):
            result = local_backend.generate(
                "Explain the source.", {"question": "Explain the slide"}, {"answer": {"type": "string"}},
                "test_page", files=visual_inputs([page_source("ch02", 28)]),
            )
        self.assertEqual(result.data["answer"], "The lecture diagram.")


class GeminiChecks(AuthenticatedEngineChecks):
    def setUp(self):
        super().setUp()
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = patch.dict(os.environ, {
            "AI_PROVIDER": "gemini", "GEMINI_API_KEY": "test-google-key", "GEMINI_MODEL": "",
            "OPENAI_API_KEY": "", "ZAJEL_DB": str(Path(state.name) / "test.sqlite3"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.calls = []
        transport = httpx.Client(transport=httpx.MockTransport(self._upstream))
        self.addCleanup(transport.close)
        post = patch("gemini_backend.httpx.post", transport.post)
        post.start()
        self.addCleanup(post.stop)

    def _upstream(self, request):
        self.assertEqual(request.url, httpx.URL(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
        ))
        self.assertEqual(request.headers["x-goog-api-key"], "test-google-key")
        self.assertNotIn("Authorization", request.headers)
        payload = json.loads(request.content)
        self.assertTrue(payload["systemInstruction"]["parts"][0]["text"])
        config = payload["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        schema = config["responseJsonSchema"]
        self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]))
        parts = payload["contents"][0]["parts"]
        context = json.loads(parts[0]["text"])
        name = schema["title"]
        self.calls.append((name, context, parts[1:]))
        if name == "connection_check":
            result = {"ready": True}
        elif name == "homework_tutor":
            self.assertNotIn("private_reference", context)
            result = {"answer": "What would the pointer contain if the list were empty?"}
        elif name == "homework_review":
            result = {"allow": True}
        elif name == "course_review":
            result = {"supported": True}
        else:
            result = {
                "decision": "answer",
                "answer": "يشير السهم إلى العقدة التالية.",
                "source_ids": [context["lecture_passages"][0]["id"]],
            }
        return httpx.Response(200, json={
            "modelVersion": "gemini-3.5-flash-lite",
            "candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [
                    {"text": "model reasoning", "thought": True},
                    {"text": json.dumps(result, ensure_ascii=False)},
                ]},
            }],
        })

    def test_connection_and_pdf_chat(self):
        self.assertEqual(self.client.get("/api/health").json()["provider"], "Gemini")
        self.assertEqual(self.client.post("/api/model/check").raise_for_status().json()["model"], "gemini-3.5-flash-lite")
        reply = self.client.post("/api/chat", json={"message": "اشرح PDF page 28 of Chapter 2"}).raise_for_status().json()
        self.assertIn("العقدة التالية", reply["reply"])
        self.assertEqual(reply["sources"][0]["url"], "/api/slides/ch02#page=28")
        self.assertEqual([call[0] for call in self.calls], ["connection_check", "course_tutor", "course_review"])
        label, pdf = self.calls[-1][2]
        self.assertIn("ch02-page-28", label["text"])
        self.assertEqual(pdf["inlineData"]["mimeType"], "application/pdf")
        data = base64.b64decode(pdf["inlineData"]["data"])
        self.assertEqual(len(PdfReader(io.BytesIO(data)).pages), 1)

    def test_homework_still_requires_review(self):
        reply = self.client.post("/api/chat", json={"message": "Give me a hint", "activity": "homework"})
        self.assertEqual(reply.raise_for_status().json()["route"], "protected")
        self.assertEqual([call[0] for call in self.calls], ["homework_tutor", "homework_review"])

    def test_gemini_outage_keeps_course_material_available(self):
        outage = httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})
        with patch("gemini_backend.httpx.post", return_value=outage) as post:
            for question, expected in (
                ("linked list", "fast"),
                ("hashing", "out_of_scope"),
                ("explain dp", "out_of_scope"),
            ):
                reply = self.client.post("/api/chat", json={"message": question}).raise_for_status().json()
                self.assertEqual(reply["route"], expected)
            post.assert_not_called()

            for question, page in (
                ("What is the head of a linked list?", "/api/slides/ch02#page=4"),
                ("Explain PDF page 28 of Chapter 2", "/api/slides/ch02#page=28"),
            ):
                reply = self.client.post("/api/chat", json={"message": question}).raise_for_status().json()
                self.assertEqual(reply["route"], "lecture_sources")
                self.assertFalse(reply["model_used"])
                self.assertEqual([source["url"] for source in reply["sources"]], [page])

            response = self.client.post("/api/chat", json={"message": "Explain polymorphism using linked lists"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"]["code"], "gemini_unavailable")
            response = self.client.post("/api/chat", json={"message": "Give me a hint", "activity": "homework"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"]["code"], "gemini_unavailable")

    def test_legacy_google_key_uses_gemini_and_wrong_provider_never_sends_it(self):
        with patch.dict(os.environ, {"AI_PROVIDER": "", "GEMINI_API_KEY": "", "OPENAI_API_KEY": "AQ.test"}):
            self.assertEqual(self.client.get("/api/health").json()["provider"], "Gemini")
            with patch.dict(os.environ, {"AI_PROVIDER": "openai"}):
                detail = self.client.post("/api/model/check").json()["detail"]
                self.assertEqual(detail["code"], "wrong_api_provider")
        self.assertEqual(self.calls, [])

    def test_invalid_google_key_error_omits_upstream_details(self):
        with patch("gemini_backend.httpx.post", return_value=httpx.Response(400, json={
            "error": {"message": "private upstream detail", "details": [{"reason": "API_KEY_INVALID"}]},
        })):
            response = self.client.post("/api/model/check")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "invalid_api_key")
        self.assertNotIn("private upstream detail", response.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
