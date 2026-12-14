IGH_PREFIX ?= /opt/etherlab
CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror

build/motorlabd: native/daemon.c native/diagnostics.c native/tlc57e.c native/engine.h
	mkdir -p build
	$(CC) $(CFLAGS) -I$(IGH_PREFIX)/include native/daemon.c native/diagnostics.c native/tlc57e.c -L$(IGH_PREFIX)/lib -Wl,-rpath,$(IGH_PREFIX)/lib -lethercat -ljansson -o $@

build/mockd: native/daemon.c native/diagnostics.c native/mock.c native/engine.h
	mkdir -p build
	$(CC) $(CFLAGS) -DMOCK_ENGINE native/daemon.c native/diagnostics.c native/mock.c -ljansson -o $@

.PHONY: check
PYTHON ?= .venv/bin/python
check: build/mockd
	$(PYTHON) -m pytest -q tests/test_ipc.py
