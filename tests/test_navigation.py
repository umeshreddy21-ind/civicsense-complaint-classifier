"""Check cross-page navigation and CSRF-protected forms using fictional accounts."""
from html.parser import HTMLParser
import re
import unittest
from urllib.parse import urljoin, urlsplit

from test_workflow import create_test_app, complaint_form
from database import db, User


class Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.forms, self.ids = [], [], set()
        self.inline = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        self.inline.extend(k for k in fields if k.startswith("on"))
        if "id" in fields:
            self.ids.add(fields["id"])
        if tag in ("a", "script", "link"):
            self.links.append(fields.get("href") or fields.get("src"))
        elif tag == "form":
            self.forms.append([fields, False])
        elif tag == "input" and fields.get("name") == "csrf_token":
            self.forms[-1][1] = bool(fields.get("value"))


class NavigationTests(unittest.TestCase):
    def test_guest_registration_stays_in_page_content_only(self):
        app = create_test_app(None, csrf=True)
        self.addCleanup(self.dispose, app)
        guest = app.test_client()
        for path in ("/", "/login", "/register"):
            with self.subTest(path=path):
                page = guest.get(path)
                self.assertEqual(page.status_code, 200)
                html = page.get_data(as_text=True)
                nav = re.search(r"<nav\b[^>]*>.*?</nav>", html, re.S)
                self.assertIsNotNone(nav)
                self.assertIn('href="/login"', nav.group())
                self.assertNotIn('href="/register"', nav.group())
                controls = Controls()
                controls.feed(html)
                self.assertEqual(controls.links.count("/register"), 0 if path == "/register" else 1)

    def test_real_forms_and_links(self):
        app = create_test_app(None, csrf=True)
        self.addCleanup(self.dispose, app)
        citizen, staff = app.test_client(), app.test_client()
        router = app.url_map.bind("localhost")

        def visit(client, path):
            page = client.get(path)
            self.assertEqual(page.status_code, 200, path)
            controls = Controls()
            controls.feed(page.get_data(as_text=True))
            self.assertFalse(controls.inline)
            for link in set(controls.links):
                self.assertTrue(link and link != "#")
                if link.startswith("#"):
                    self.assertIn(link[1:], controls.ids)
                else:
                    url = urlsplit(urljoin(path, link))
                    self.assertFalse(url.netloc)
                    response = client.get(link, follow_redirects=True)
                    self.assertEqual(response.status_code, 200, link)
                    response.close()
            for fields, protected in controls.forms:
                method = fields.get("method", "get").upper()
                target = urlsplit(fields.get("action", path)).path
                router.match(target, method=method)
                if method == "POST":
                    self.assertTrue(protected)
                if "delete" in target:
                    self.assertTrue(fields.get("data-confirm-delete"))
                    self.assertIn("data-prevent-duplicate", fields)
            return page

        def post(client, source, target, data):
            form = client.get(source)
            csrf = re.search(rb'name="csrf_token" value="([^"]+)"', form.data)
            self.assertIsNotNone(csrf)
            r = client.post(target, data={**data, "csrf_token": csrf[1].decode()})
            self.assertEqual(r.status_code, 302, target)
            return r.location

        for page in ("/", "/login", "/register"):
            visit(citizen, page)
        for client, name in ((citizen, "owner"), (staff, "staff")):
            post(client, "/register", "/register", dict(
                full_name="Demo Person", email=f"{name}@example.test",
                password="fictional login for tests", profile_consent="yes"))
        with app.app_context():
            user = db.session.scalar(db.select(User).where(User.email == "staff@example.test"))
            user.is_admin = True
            db.session.commit()
        detail = post(citizen, "/complaints/new", "/complaints/new", complaint_form())
        self.assertTrue(detail.startswith("/complaint/"))
        for page in ("/dashboard", "/profile", "/history", "/complaints/new",
                     detail, detail + "/email-preview"):
            visit(citizen, page)
        self.assertEqual(citizen.get("/admin").status_code, 403)
        visit(staff, "/admin")
        for value in ("Reviewed", "Resolved"):
            post(staff, "/admin", "/admin" + detail + "/status", {"status": value})
            self.assertIn(value.encode(), visit(citizen, detail).data)
        post(citizen, "/profile", "/account/delete-request", {})
        visit(staff, "/admin/deletion-requests")
        post(staff, "/admin", "/logout", {})
        self.assertEqual(staff.get("/admin").status_code, 302)

    @staticmethod
    def dispose(app):
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
