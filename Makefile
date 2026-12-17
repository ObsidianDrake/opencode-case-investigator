PYTHON ?= python3.9
VENV := backend/venv/bin/python
NPM ?= npm
WORKSPACE_DIR := investigator/workspace
WORKSPACE_FILES := ssh-askpass evidence.py file_queries.py git_queries.py shell_queries.py query_sandbox.py
CONFIG ?=
config_arg = $(if $(CONFIG),--config "$(CONFIG)")
.PHONY: all check-python check-venv venv backend frontend executable package-backend test test-backend run clean
all: executable
check-python:
	@"$(PYTHON)" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9, 10) else "Python 3.9.10 or newer is required")'
check-venv: check-python
	@if test -e backend/venv; then \
		test -f backend/venv/pyvenv.cfg && "$(VENV)" -c 'import sys; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info >= (3, 9, 10) else 1)' && "$(VENV)" -m pip --version >/dev/null || \
		{ echo 'backend/venv is incomplete or unsupported. Move it aside, then run make venv PYTHON=/absolute/path/to/python3.9 (Python >= 3.9.10 with ensurepip is required).' >&2; exit 1; }; \
	fi
venv: check-venv
	@if ! test -f backend/venv/pyvenv.cfg; then \
		"$(PYTHON)" -c 'import ensurepip' || { echo 'The selected Python needs ensurepip/venv support before creating backend/venv.' >&2; exit 1; }; \
		"$(PYTHON)" -m venv backend/venv; \
	fi
backend: backend/venv/.installed
backend/venv/.installed: backend/requirements.txt | venv
	$(VENV) -m pip install -r $<
	touch $@
frontend/node_modules/.installed: frontend/package.json frontend/package-lock.json
	cd frontend && $(NPM) ci --include=dev --no-audit --no-fund
	touch $@
frontend: frontend/node_modules/.installed
	cd frontend && $(NPM) run build
executable: frontend
executable package-backend: backend
	$(VENV) -m pip install 'pyinstaller==6.22.3'
	@$(VENV) -c 'import platform, sys, PyInstaller; print("Python %s (%s), PyInstaller %s" % (platform.python_version(), sys.executable, PyInstaller.__version__))'
	cd backend && venv/bin/python -m PyInstaller --clean --noconfirm --onefile --name case-investigator --add-data '../frontend/dist:frontend/dist' \
		$(foreach file,$(WORKSPACE_FILES),--add-data '$(WORKSPACE_DIR)/$(file):$(WORKSPACE_DIR)') run_api.py
test: frontend test-frontend
.PHONY: test-frontend
test-frontend:
	node --test frontend/tests/*.test.js
test test-backend: backend
	cd backend && venv/bin/python -m unittest discover -s tests -v
run: backend frontend
	$(VENV) backend/run_api.py $(config_arg)
clean:
	rm -rf frontend/dist backend/build backend/dist backend/case-investigator.spec
