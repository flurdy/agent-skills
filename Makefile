SHELL := /usr/bin/env bash

ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
SHARED_REPO ?= $(ROOT_DIR)
PRIVATE_REPO ?= $(ROOT_DIR)/../agent-skills-private

SKILLS_DIR ?= $(HOME)/.agents/skills
CLAUDE_SKILLS_DIR ?= $(HOME)/.claude/skills
LEGACY_CODEX_SKILLS_DIR ?= $(HOME)/.codex/skills
AGENTS_DIR ?= $(HOME)/.claude/agents
PROMPTS_DIR ?= $(HOME)/.agents/prompts
PI_PROMPTS_DIR ?= $(HOME)/.pi/agent/prompts
CLAUDE_COMMANDS_DIR ?= $(HOME)/.claude/commands

# shared private machine clients
LAYERS_ORDER ?= shared private machine clients

ASSEMBLE := ./assemble.sh

COMMON_ENV := SHARED_REPO="$(SHARED_REPO)" PRIVATE_REPO="$(PRIVATE_REPO)" \
  SKILLS_DIR="$(SKILLS_DIR)" CLAUDE_SKILLS_DIR="$(CLAUDE_SKILLS_DIR)" \
  LEGACY_CODEX_SKILLS_DIR="$(LEGACY_CODEX_SKILLS_DIR)" \
  PROMPTS_DIR="$(PROMPTS_DIR)" PI_PROMPTS_DIR="$(PI_PROMPTS_DIR)" \
  CLAUDE_COMMANDS_DIR="$(CLAUDE_COMMANDS_DIR)" LAYERS_ORDER="$(LAYERS_ORDER)"
CLAUDE_ENV := $(COMMON_ENV) AGENTS_DIR="$(AGENTS_DIR)"
CODEX_ENV := $(COMMON_ENV) SKIP_AGENTS=1 SKIP_PROMPTS=1

.PHONY: help check test test-session-boundaries test-portability test-contract-check lint-python clean-code security-scan validate-skills test-validate-skills test-assemble test-artifact-hygiene test-second-opinion test-trello-beads test-project-brief test-skill-pilot test-architect test-do-i-need-this test-plan-to-backlog test-beads test-next test-handoffs test-pi-spend test-pickup test-plan-day test-review-pr test-review-requests test-pr-feedback test-pr-feedback-actions test-git-pr-lifecycle test-rebase test-total-review test-ready-to-merge test-ready-to-release test-thoughtbox test-release-ci test-release-order test-release-state test-release-status test-today test-yesterday test-wrap-up test-watch-pr-feedback test-watch-prs test-watch-release test-watch-review-requests test-watch-rollouts test-watch-protocols list doctor doctor-codex clean clean-dry-run apply apply-plan apply-codex dry-run dry-run-codex

help:
	@echo "make check   (clean-code, lint-python, validate-skills, security-scan, test)"
	@echo "make test    (every test-* suite)"
	@echo "make lint-python"
	@echo "make clean-code"
	@echo "make security-scan"
	@echo "make validate-skills"
	@echo "make test-validate-skills"
	@echo "make test-assemble"
	@echo "make test-contract-check"
	@echo "make test-portability"
	@echo "make test-isolated-tmp"
	@echo "make test-prompt-catalog"
	@echo "make test-table-glyphs"
	@echo "make test-session-boundaries"
	@echo "make test-artifact-hygiene"
	@echo "make test-second-opinion"
	@echo "make test-trello-beads"
	@echo "make test-project-brief"
	@echo "make test-skill-pilot"
	@echo "make test-architect"
	@echo "make test-do-i-need-this"
	@echo "make test-pedantic-review"
	@echo "make test-verify-task"
	@echo "make test-sanity-check"
	@echo "make test-reassess"
	@echo "make test-pair-programming"
	@echo "make test-peer-session"
	@echo "make test-herdr-core"
	@echo "make test-workspace-sync"
	@echo "make test-plan-to-backlog"
	@echo "make test-thoughtbox"
	@echo "make test-beads"
	@echo "make test-triage"
	@echo "make test-beads-setup  # BEADS_NATIVE_SETUP_TESTS=1 enables isolated bd characterization"
	@echo "make test-beads-migrate"
	@echo "make test-beads-migrate-cli  # optional installed CLI help only"
	@echo "make test-next"
	@echo "make test-next-pi (optional Node/public lease observer fixtures)"
	@echo "make test-landscape"
	@echo "make test-handoffs"
	@echo "make test-pi-spend"
	@echo "make test-prompt-patterns"
	@echo "make test-pickup"
	@echo "make test-review-pr"
	@echo "make test-pr-status"
	@echo "make test-pr-reviewers"
	@echo "make test-review-requests"
	@echo "make test-pr-feedback"
	@echo "make test-pr-feedback-actions"
	@echo "make test-git-pr-lifecycle"
	@echo "make test-rebase"
	@echo "make test-total-review"
	@echo "make test-ready-to-merge"
	@echo "make test-ready-to-release"
	@echo "make test-release-ci"
	@echo "make test-release-order"
	@echo "make test-release-state"
	@echo "make test-release-status"
	@echo "make test-today"
	@echo "make test-yesterday"
	@echo "make test-wrap-up"
	@echo "make test-watch-pr-feedback"
	@echo "make test-watch-prs"
	@echo "make test-watch-release"
	@echo "make test-watch-review-requests"
	@echo "make test-watch-rollouts"
	@echo "make test-watch-protocols"
	@echo "make test-watch-telemetry"
	@echo "make list"
	@echo "make doctor"
	@echo "make doctor-codex    # compatibility alias; same shared skill root"
	@echo "make apply PROFILE=my-machine"
	@echo "make apply MACHINE=my-machine CLIENTS='my-client my-other-client'"
	@echo "make apply-codex PROFILE=my-machine  # compatibility alias; skips agents and prompts"
	@echo "make dry-run PROFILE=my-machine"
	@echo "make apply-plan      # read-only apply-plan/v1 JSON; bind a run with make apply EXPECT_PLAN_SHA256=<sha256>"
	@echo "make dry-run-codex PROFILE=my-machine"
	@echo "make clean"
	@echo "make clean-dry-run"
	@echo ""
	@echo "Vars:"
	@echo "  SKILLS_DIR=$(SKILLS_DIR)"
	@echo "  CLAUDE_SKILLS_DIR=$(CLAUDE_SKILLS_DIR)"
	@echo "  LEGACY_CODEX_SKILLS_DIR=$(LEGACY_CODEX_SKILLS_DIR)"
	@echo "  PROMPTS_DIR=$(PROMPTS_DIR)"
	@echo "  PI_PROMPTS_DIR=$(PI_PROMPTS_DIR)"
	@echo "  CLAUDE_COMMANDS_DIR=$(CLAUDE_COMMANDS_DIR)"
	@echo "  LAYERS_ORDER='$(LAYERS_ORDER)'"

clean-code:
	@command -v shellcheck >/dev/null 2>&1 || { echo "ERROR: shellcheck is required" >&2; exit 127; }
	@find . -type f -name '*.sh' -not -path './.git/*' -exec bash -n {} \;
	@find . -type f -name '*.sh' -not -path './.git/*' -exec shellcheck --severity=warning {} +

# Every test-* suite. test-pr-feedback-actions and the individual watch-* suites
# are omitted because test-pr-feedback and test-watch-protocols already run them.
TEST_TARGETS := test-validate-skills test-assemble test-session-boundaries test-portability test-isolated-tmp test-prompt-catalog test-table-glyphs test-contract-check test-artifact-hygiene \
  test-second-opinion test-trello-beads test-project-brief test-outstanding-work test-skill-pilot \
  test-architect test-do-i-need-this test-pedantic-review test-verify-task test-sanity-check test-skills-review test-reassess test-pair-programming test-peer-session test-herdr-core test-workspace-sync test-dependabot-remediation test-plan-to-backlog test-triage test-beads test-beads-setup test-beads-migrate test-next test-landscape test-handoffs \
  test-pi-spend test-prompt-patterns test-pickup test-review-pr test-thoughtbox test-pr-status test-pr-reviewers test-review-requests test-request-review test-pr-feedback \
  test-git-pr-lifecycle test-rebase test-total-review test-ready-to-merge test-ready-to-release test-release-ci test-release-order test-release-state test-release-status \
  test-today test-wrap-up test-watch-protocols test-watch-telemetry test-model-update-check test-vulnerability-triage

test: $(TEST_TARGETS)

# Every test-* recipe line runs with a private TMPDIR that is removed afterwards.
test-%: SHELL := $(ROOT_DIR)/scripts/isolated-tmp-shell.sh

# The gate a change should pass before review.
check: clean-code lint-python validate-skills security-scan test

lint-python:
	@command -v ruff >/dev/null 2>&1 || { echo "ERROR: ruff is required (pip install ruff)" >&2; exit 127; }
	@ruff check .

security-scan:
	@./scripts/security-scan.sh

validate-skills:
	@python3 scripts/validate-skills.py

test-validate-skills:
	@python3 -m unittest discover -s tests -p 'test_validate_skills.py'

test-assemble:
	@python3 -m unittest discover -s tests -p 'test_assemble.py'

test-session-boundaries:
	@python3 -m unittest discover -s tests -p 'test_session_boundaries.py'

test-portability:
	@python3 -m unittest discover -s tests -p 'test_portability.py'

.PHONY: test-isolated-tmp

test-isolated-tmp:
	@python3 -m unittest discover -s tests -p 'test_isolated_tmp.py'

.PHONY: test-prompt-catalog test-table-glyphs

test-table-glyphs:
	@python3 -m unittest discover -s tests -p 'test_table_glyphs.py'

test-prompt-catalog:
	@python3 -m unittest discover -s tests -p 'test_prompt_catalog.py'

test-contract-check:
	@python3 -m unittest discover -s skills/contract-check/tests -p 'test_*.py'

test-artifact-hygiene:
	@skills/artifact-hygiene/tests/test-skill-contract.sh
	@python3 -m unittest discover -s skills/artifact-hygiene/tests -p 'test_artifact_hygiene.py'

.PHONY: test-billing-evidence
# Optional cross-repository producer check; requires an explicitly selected package.
test-billing-evidence:
	@test -n "$(MODEL_POLICY_PACKAGE)" || { echo "MODEL_POLICY_PACKAGE is required" >&2; exit 2; }
	@MODEL_POLICY_PACKAGE="$(MODEL_POLICY_PACKAGE)" python3 -m unittest discover -s skills/second-opinion/tests -p 'test_billing_evidence.py'

test-second-opinion:
	@python3 -B -m unittest discover -s skills/second-opinion/tests -p 'test_panel_stdin.py'
	@python3 -m unittest discover -s skills/second-opinion/tests -p 'test_billing_evidence.py'
	@python3 -m unittest discover -s skills/second-opinion/tests -p 'test_subscription_route_check.py'
	@python3 -B -m unittest discover -s skills/second-opinion/tests -p 'test_disabled_models.py'
	@python3 -B -m unittest discover -s skills/second-opinion/tests -p 'test_permissions.py'
	@skills/second-opinion/tests/test-skill-contract.sh
	@skills/second-opinion/tests/test-review-panel.sh
	@skills/second-opinion/tests/test-openrouter-panel.sh

test-trello-beads:
	@skills/trello-beads/tests/test_trello_requests.sh
	@skills/trello-beads/tests/test_trello_workflows.sh

test-project-brief:
	@skills/project-brief/tests/test-collect.sh
	@python3 -m unittest discover -s skills/project-brief/tests -p 'test_evaluation.py'

.PHONY: test-outstanding-work
test-outstanding-work:
	@skills/outstanding-work/tests/test-collect.sh

test-skill-pilot:
	@python3 -m unittest discover -s tests -p 'test_run_skill_pilot.py'

.PHONY: test-pedantic-review test-verify-task test-sanity-check test-skills-review test-reassess test-pair-programming test-peer-session test-herdr-core test-workspace-sync

test-architect:
	@bash skills/architect/tests/test-skill-contract.sh

test-do-i-need-this:
	@bash skills/do-i-need-this/tests/test-skill-contract.sh

test-pedantic-review:
	@bash skills/pedantic-review/tests/test-skill-contract.sh

test-verify-task:
	@bash skills/verify-task/tests/test-skill-contract.sh

test-sanity-check:
	@python3 -B -m unittest discover -s skills/sanity-check/tests

test-skills-review:
	@python3 -B -m unittest discover -s skills/skills-review/tests

test-reassess:
	@python3 -B -m unittest discover -s skills/reassess/tests

test-pair-programming:
	@python3 -B -m unittest discover -s skills/pair-programming/tests

test-peer-session:
	@python3 -B -m unittest discover -s skills/peer-session/tests

test-herdr-core:
	@python3 -B -m unittest discover -s skills/herdr-core/tests

test-workspace-sync:
	@python3 -B -m unittest discover -s skills/workspace-sync/tests

.PHONY: test-vulnerability-triage
test-vulnerability-triage:
	@python3 -B -m unittest discover -s skills/vulnerability-triage/tests -p 'test_*.py'

.PHONY: test-dependabot-remediation
test-dependabot-remediation:
	@python3 -B -m unittest discover -s skills/dependabot-remediation/tests -p 'test_*.py'

test-plan-to-backlog:
	@skills/plan-to-backlog/tests/test-helpers.sh
	@skills/plan-to-backlog/tests/test-skill-contract.sh
	@python3 -m unittest discover -s skills/plan-to-backlog/tests -p 'test_decision_fixtures.py'

test-thoughtbox:
	@bash skills/thoughtbox/tests/test-skill-contract.sh
	@python3 -m unittest discover -s skills/thoughtbox/tests -p 'test_*.py'

.PHONY: test-triage
test-triage:
	@python3 -B -m unittest discover -s skills/triage/tests -p 'test_*.py'

test-beads:
	@python3 -m unittest discover -s skills/beads/tests -p 'test_*cleanup.py'
	@bash skills/beads/tests/test-skill-contract.sh
	@bash skills/beads/tests/test-consumer-routing.sh
	@python3 -m unittest discover -s skills/next/tests -p 'test_next_select.py'

.PHONY: test-beads-setup test-beads-migrate test-beads-migrate-cli

test-beads-setup:
	@python3 -m unittest discover -s skills/beads-setup/tests -p 'test_*.py'

test-beads-migrate:
	@python3 -m unittest discover -s skills/beads-migrate-to-dolt/tests -p 'test_*.py'

test-beads-migrate-cli:
	@python3 skills/beads-migrate-to-dolt/tests/check_cli_help.py

test-next:
	@python3 -m unittest discover -s skills/next/tests -p 'test_*.py'

.PHONY: test-next-pi
test-next-pi:
	@node --check skills/next/pi/index.ts
	@node --test skills/next/tests/lease-*.test.mjs

.PHONY: test-landscape
test-landscape:
	@python3 -B -m unittest discover -s skills/landscape/tests -p 'test_*.py'

test-pickup:
	@python3 -m unittest discover -s skills/pickup/tests -p 'test_*.py'

test-plan-day:
	@python3 -m unittest discover -s skills/plan-day/tests -p 'test_*.py'

test-handoffs:
	@python3 -m unittest discover -s skills/handoffs/tests -p 'test_*.py'

.PHONY: test-model-update-check
test-model-update-check:
	@skills/model-update-check/tests/test-model-update-check.sh
	@python3 -B -m unittest discover -s skills/model-update-check/tests -p 'test_*.py'

test-pi-spend:
	@python3 -m unittest discover -s skills/pi-spend/tests -p 'test_*.py'

.PHONY: test-prompt-patterns
test-prompt-patterns:
	@python3 -B -m unittest discover -s skills/prompt-patterns/tests -p 'test_*.py'

test-review-pr:
	@python3 -m unittest discover -s skills/review-pr/tests -p 'test_snapshot.py'
	@bash skills/review-pr/tests/test-wrappers.sh
	@bash skills/review-pr/tests/test-skill-contract.sh

.PHONY: test-pr-status test-pr-reviewers

test-pr-reviewers:
	@python3 -B -m unittest discover -s skills/pr-reviewers/tests -p 'test_*.py'

test-pr-status:
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_jira_read.py'
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_pr_details.py'
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_format_pr_tables.py'
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_github_remote.py'
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_pr_lists.py'

test-review-requests:
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_request_feedback.py'
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_review_request_queue.py'
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_checkout_resolver.py'
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_channel_requests.py'
	@python3 -B -m unittest discover -s skills/pr-status/tests -p 'test_request_dashboard.py'

test-request-review:
	@python3 -B -m unittest discover -s skills/request-review/tests -p 'test_review_thread.py'
	@python3 -B -m unittest discover -s skills/request-review/tests -p 'test_default_selection.py'

test-pr-feedback-actions:
	@bash skills/review-comments/tests/test-attended-contract.sh
	@bash skills/reply-comments/tests/test-attended-contract.sh

test-pr-feedback: test-pr-feedback-actions
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_feedback_inventory.py'
	@python3 -m unittest discover -s skills/pr-status/tests -p 'test_inline_comments.py'
	@bash skills/pr-status/tests/test-feedback-contract.sh

test-git-pr-lifecycle:
	@bash skills/start-ticket/tests/test-branch-preflight.sh
	@bash skills/start-ticket/tests/test-lifecycle-contract.sh
	@bash skills/create-pr/tests/test-required-sections.sh
	@python3 -B -m unittest discover -s skills/complete-task/tests -p 'test_*.py'

test-rebase:
	@bash skills/rebase/tests/test-rebase-range.sh
	@bash skills/rebase/tests/test-skill-contract.sh
	@python3 -m unittest discover -s skills/rebase/tests -p 'test_upstream.py'

test-total-review:
	@python3 -m unittest discover -s skills/total-review/tests -p 'test_*.py'

test-ready-to-merge:
	@bash skills/ready-to-merge/tests/test-skill-contract.sh
	@python3 -m unittest discover -s skills/ready-to-merge/tests -p 'test_branch_wrappers.py'
	@python3 -m unittest discover -s skills/ready-to-merge/tests -p 'test_merge_timing.py'
	@python3 -m unittest discover -s skills/ready-to-merge/tests -p 'test_default_sync.py'

test-ready-to-release:
	@python3 -m unittest discover -s skills/ready-to-release/tests -p 'test_*.py'
	@bash skills/ready-to-release/tests/test-skill-contract.sh

test-release-ci:
	@python3 -m unittest discover -s skills/release-manager/tests -p 'test_release_ci.py'
	@bash skills/release-manager/tests/test-skill-contract.sh

test-release-order:
	@python3 -m unittest discover -s skills/release-manager/tests -p 'test_release_order.py'
	@bash skills/release-manager/tests/test-skill-contract.sh

test-release-state:
	@python3 -m unittest discover -s skills/release-manager/tests -p 'test_release_state.py'
	@bash skills/release-manager/tests/test-skill-contract.sh

test-release-status:
	@bash skills/release-status/tests/test-skill-contract.sh

test-today:
	@bash skills/today/tests/test-skill-contract.sh
	@bash skills/today/tests/test-yesterday-prompt.sh

test-yesterday:
	@bash skills/today/tests/test-yesterday-prompt.sh

test-wrap-up:
	@bash skills/wrap-up/tests/test-activity.sh
	@bash skills/wrap-up/tests/test-multirepo.sh
	@python3 -m unittest discover -s skills/wrap-up/tests -p 'test_*.py'
	@bash skills/wrap-up/tests/test-skill-contract.sh

test-watch-pr-feedback:
	@bash skills/watch-pr-feedback/tests/test-skill-contract.sh

test-watch-prs:
	@bash skills/watch-prs/tests/test-skill-contract.sh

test-watch-release:
	@bash skills/watch-release/tests/test-skill-contract.sh

test-watch-review-requests:
	@bash skills/watch-review-requests/tests/test-skill-contract.sh

test-watch-rollouts:
	@bash skills/circleci-status/tests/test-status.sh
	@bash skills/watch-rollout/tests/test-skill-contract.sh
	@bash skills/watch-actions-rollout/tests/test-skill-contract.sh
	@bash skills/watch-flux-rollout/tests/test-skill-contract.sh

test-watch-protocols: test-watch-pr-feedback test-watch-prs test-watch-release test-watch-review-requests test-watch-rollouts

.PHONY: test-watch-telemetry

test-watch-telemetry:
	@python3 -m unittest discover -s skills/watch-telemetry/tests -p 'test_*.py'

list:
	@$(CLAUDE_ENV) $(ASSEMBLE) list

doctor:
	@$(CLAUDE_ENV) $(ASSEMBLE) doctor

doctor-codex:
	@$(CODEX_ENV) $(ASSEMBLE) doctor

clean:
	@$(CLAUDE_ENV) $(ASSEMBLE) clean

clean-dry-run:
	@$(CLAUDE_ENV) $(ASSEMBLE) clean --dry-run

apply:
	@$(CLAUDE_ENV) $(ASSEMBLE) apply \
	    $(if $(PROFILE),--profile "$(PROFILE)",) \
	    $(if $(MACHINE),--machine "$(MACHINE)",) \
	    $(if $(CLIENTS),--clients "$(CLIENTS)",) \
	    $(if $(EXPECT_PLAN_SHA256),--expect-plan "$(EXPECT_PLAN_SHA256)",)

# Read-only apply-plan/v1 JSON on stdout; make apply EXPECT_PLAN_SHA256=<sha256 of it> binds a run to it.
apply-plan:
	@$(CLAUDE_ENV) $(ASSEMBLE) apply --plan \
	    $(if $(PROFILE),--profile "$(PROFILE)",) \
	    $(if $(MACHINE),--machine "$(MACHINE)",) \
	    $(if $(CLIENTS),--clients "$(CLIENTS)",)

apply-codex:
	@$(CODEX_ENV) $(ASSEMBLE) apply \
	    $(if $(PROFILE),--profile "$(PROFILE)",) \
	    $(if $(MACHINE),--machine "$(MACHINE)",) \
	    $(if $(CLIENTS),--clients "$(CLIENTS)",)

dry-run:
	@$(CLAUDE_ENV) $(ASSEMBLE) apply --dry-run \
	    $(if $(PROFILE),--profile "$(PROFILE)",) \
	    $(if $(MACHINE),--machine "$(MACHINE)",) \
	    $(if $(CLIENTS),--clients "$(CLIENTS)",)

dry-run-codex:
	@$(CODEX_ENV) $(ASSEMBLE) apply --dry-run \
	    $(if $(PROFILE),--profile "$(PROFILE)",) \
	    $(if $(MACHINE),--machine "$(MACHINE)",) \
	    $(if $(CLIENTS),--clients "$(CLIENTS)",)
