.PHONY: install demo test check uninstall
install:
	bash scripts/install.sh
demo:
	python3 scripts/demo.py
test:
	python3 -m pytest -q && python3 autopilot/judge.py --selftest
check:
	python3 autopilot/candidate.py --check
uninstall:
	bash scripts/install.sh --uninstall
