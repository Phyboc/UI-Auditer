"""Tests for ui_auditer.policy — origins, sealing and destructive clicks."""

import pytest

from ui_auditer.policy import (
    ActionBlocked,
    ActionPolicy,
    origin_of,
    same_origin,
)


class TestOrigins:
    def test_origin_is_lowercased_and_keeps_the_port(self):
        assert origin_of("HTTPS://Example.COM:8443/x") == "https://example.com:8443"

    def test_relative_url_inherits_the_base(self):
        assert same_origin("/pricing", "https://example.com")
        assert same_origin("docs", "https://example.com/app/")

    def test_different_host_scheme_or_protocol_relative_url_is_not_same(self):
        assert not same_origin("https://other.example/x", "https://example.com")
        assert not same_origin("http://example.com/x", "https://example.com")
        assert not same_origin("//other.example/x", "https://example.com")
        assert not same_origin("mailto:hello@example.com", "https://example.com")

    def test_file_urls_share_one_local_origin(self):
        assert origin_of("file:///tmp/a.html") == "file://"
        assert same_origin("file:///tmp/b.html", "file:///tmp/a.html")

    def test_a_url_without_an_origin_is_refused(self):
        assert origin_of("about:blank") is None


class TestPolicy:
    def test_for_start_seals_the_first_origin(self):
        policy = ActionPolicy.for_start("https://good.example")
        assert policy.allows_url("https://good.example/pricing")
        assert not policy.allows_url("https://other.example/pricing")

    def test_seal_is_idempotent(self):
        policy = ActionPolicy.for_start("https://good.example")
        assert policy.seal("https://other.example") is policy

    def test_extra_origins_are_added(self):
        policy = ActionPolicy.for_start("https://good.example").with_origins([
            "https://extra.example/docs",
        ])
        assert policy.allows_url("https://good.example/")
        assert policy.allows_url("https://extra.example/pricing")
        assert not policy.allows_url("https://third.example/")

    def test_an_originless_url_is_a_clear_error(self):
        with pytest.raises(ValueError, match="origin"):
            ActionPolicy().with_origins(["not-a-url"])

    def test_destructive_click_is_refused_by_default(self):
        policy = ActionPolicy.for_start("https://good.example")
        with pytest.raises(ActionBlocked, match="read-only policy"):
            policy.require_click("Delete account")
        with pytest.raises(ActionBlocked):
            policy.require_click("Sign out")

    def test_safe_click_and_cancel_are_allowed(self):
        policy = ActionPolicy.for_start("https://good.example")
        policy.require_click("Create account")
        policy.require_click("Cancel")  # closing a dialog is not destructive

    def test_destructive_click_can_be_opted_into(self):
        policy = ActionPolicy.for_start("https://good.example").with_destructive()
        policy.require_click("Delete account")
        assert policy.allow_destructive is True


class TestSubmitGate:
    def test_submitting_is_allowed_by_default(self):
        policy = ActionPolicy.for_start("https://good.example")
        policy.require_click("Create account", submits=True)
        assert policy.allow_submit is True

    def test_denied_submit_refuses_a_form_control(self):
        policy = ActionPolicy.for_start("https://good.example").without_submit()
        with pytest.raises(ActionBlocked, match="deny-submit"):
            policy.require_click("Create account", submits=True)
        policy.require_click("Create account")  # an ordinary control still works

    def test_submit_is_refused_even_when_destructive_clicks_are_allowed(self):
        policy = (ActionPolicy.for_start("https://good.example")
                  .with_destructive().without_submit())
        with pytest.raises(ActionBlocked, match="submit a form"):
            policy.require_click("Place order", submits=True)


class TestDeniedPaths:
    def test_a_denied_path_refuses_navigation_on_an_allowed_origin(self):
        policy = ActionPolicy.for_start("https://good.example").with_denied_paths(
            ["/settings"]
        )
        assert policy.allows_url("https://good.example/pricing")
        assert not policy.allows_url("https://good.example/settings")
        with pytest.raises(ActionBlocked, match="denied path"):
            policy.require_url("https://good.example/settings")

    def test_a_denied_prefix_stops_at_a_path_boundary(self):
        policy = ActionPolicy.for_start("https://good.example").with_denied_paths(
            ["/settings"]
        )
        assert not policy.allows_url("https://good.example/settings/account")
        assert policy.allows_url("https://good.example/settings-backup")

    def test_a_bare_name_is_accepted_and_normalised(self):
        policy = ActionPolicy.for_start("https://good.example").with_denied_paths(
            ["billing/"]
        )
        assert policy.deny_paths == frozenset({"/billing"})
        assert not policy.allows_url("https://good.example/billing")