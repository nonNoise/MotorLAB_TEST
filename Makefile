IGH_PREFIX ?= /opt/etherlab
CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror
build/tlc57e: native/tlc57e.c
	mkdir -p build
	$(CC) $(CFLAGS) -I$(IGH_PREFIX)/include $< -L$(IGH_PREFIX)/lib -Wl,-rpath,$(IGH_PREFIX)/lib -lethercat -o $@
