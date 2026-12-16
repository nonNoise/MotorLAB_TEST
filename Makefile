.DEFAULT_GOAL := build/motorlabd
IGH_PREFIX ?= /opt/etherlab
CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror

build/motorlab-scan: build/model_config.h native/scan.c
	mkdir -p build
	$(CC) $(CFLAGS) -Ibuild -I$(IGH_PREFIX)/include native/scan.c -L$(IGH_PREFIX)/lib -Wl,-rpath,$(IGH_PREFIX)/lib -lethercat -ljansson -o $@

build/motorlabd: build/motorlab-scan build/model_config.h native/daemon.c native/diagnostics.c native/drive_state.h native/supervisor.h native/tlc57e.c native/startup.c native/startup.h native/engine.h native/excitation.h native/stop_trace.h
	mkdir -p build
	$(CC) $(CFLAGS) -Ibuild -I$(IGH_PREFIX)/include native/daemon.c native/diagnostics.c native/tlc57e.c native/startup.c -L$(IGH_PREFIX)/lib -Wl,-rpath,$(IGH_PREFIX)/lib -lethercat -ljansson -lm -o $@

build/mockd: build/model_config.h native/daemon.c native/diagnostics.c native/drive_state.h native/mock.c native/engine.h native/excitation.h native/stop_trace.h
	mkdir -p build
	$(CC) $(CFLAGS) -Ibuild -DMOCK_ENGINE native/daemon.c native/diagnostics.c native/mock.c -ljansson -lm -o $@

build/model_config.h: models/cia402_limits.json models/active.json $(wildcard models/*.driver.json) scripts/model_header.py motorlab/models.py
	python3 -m scripts.model_header

.PHONY: check
PYTHON ?= .venv/bin/python
build/test-startup: build/model_config.h tests/test_startup.c native/startup.c native/startup.h
	mkdir -p build
	$(CC) $(CFLAGS) -Ibuild tests/test_startup.c -o $@

build/test-drive: tests/test_drive.c native/drive_state.h
	mkdir -p build
	$(CC) $(CFLAGS) -Ibuild tests/test_drive.c -o $@

build/test-excitation: tests/test_excitation.c native/excitation.h
	mkdir -p build
	$(CC) $(CFLAGS) tests/test_excitation.c -lm -o $@

build/test-supervisor: tests/test_supervisor.c native/supervisor.h native/stop_trace.h
	mkdir -p build
	$(CC) $(CFLAGS) tests/test_supervisor.c -lm -o $@

check: build/test-supervisor build/mockd build/test-startup build/test-drive build/test-excitation
	./build/test-supervisor
	./build/test-excitation
	./build/test-drive
	./build/test-startup
	$(PYTHON) -m pytest -q tests/test_ipc.py
