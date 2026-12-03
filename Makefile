# Convenience targets. All use the local uv venv against the running compose stack.
.PHONY: up seed test eval charts tests-md scan reset
up:        ; docker compose up --build -d
seed:      ; uv run python -m demo.seed.generate
test:      ; uv run pytest -q --junitxml=eval/results/junit.xml
eval:
	uv run python -m eval.discovery_ablation --setups rules qwen-masked qwen-raw --subjects 10
	uv run python -m eval.completeness --provider ollama-local --subjects u0001 u0002 u0003
	uv run python -m eval.repeat_and_tamper repeat --provider ollama-local --subject u0003 --runs 3
	uv run python -m eval.repeat_and_tamper tamper
charts:    ; uv run python -m eval.charts
tests-md:  ; uv run python scripts/make_tests_md.py
scan:      ; ./scripts/secret_scan.sh
# Clean slate before recording the demo: empty Veridel state, fresh synthetic ChaiCart data.
reset:
	uv run veridel init-db --drop
	uv run python -m demo.seed.generate
	curl -s -X POST localhost:58102/admin/config -H 'content-type: application/json' -d '{"mode":"first_n:2"}'
