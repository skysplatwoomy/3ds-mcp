CC ?= cc
CFLAGS ?= -O2 -g
COMMON := $(wildcard console/common/*.c) build/monocypher.o
SIM := $(wildcard console/sim/*.c)
HEADERS := $(wildcard console/common/*.h) console/vendor/monocypher/monocypher.h
INCLUDE := -Iconsole/common -Iconsole/vendor/monocypher
WARN := -DBLAKE2_NO_UNROLLING -std=c11 -Wall -Wextra -Werror
PYTHON ?= .venv/bin/python

.PHONY: sim test console lint clean
sim: build/3ds-mcp-sim

build/monocypher.o: console/vendor/monocypher/monocypher.c console/vendor/monocypher/monocypher.h
	mkdir -p build
	$(CC) $(CFLAGS) $(WARN) -c $< -o $@

build/3ds-mcp-sim: $(COMMON) $(SIM) $(HEADERS)
	mkdir -p build
	$(CC) $(CFLAGS) $(WARN) $(INCLUDE) $(COMMON) $(SIM) -o $@

test: sim
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check src tests scripts examples
	$(PYTHON) -m ruff format --check src tests scripts examples

console:
	$(PYTHON) scripts/build_console.py

clean:
	rm -f build/3ds-mcp-sim build/monocypher.o build/installer-io.o build/3dsmcp.o build/installer-test build/selector-test build/telemetry-test
	rm -f build/payload.h build/application.rsf build/banner.* build/icon.* build/silence.wav
	rm -rf build/console build/manager-romfs build/Luma3DS-* build/parser-test

build/installer-test: tests/installer.c console/manager/install.c console/manager/install.h build/monocypher.o $(HEADERS)
	mkdir -p build
	$(CC) $(CFLAGS) $(WARN) $(INCLUDE) -Iconsole/manager -Drename=test_rename -Dunlink=test_unlink -Dfwrite=test_write -c console/manager/install.c -o build/installer-io.o
	$(CC) $(CFLAGS) $(WARN) $(INCLUDE) -Iconsole/manager tests/installer.c build/installer-io.o build/monocypher.o -o $@

build/telemetry-test: examples/telemetry/main.c console/sdk/3dsmcp.c console/sdk/3dsmcp.h
	mkdir -p build
	$(CC) $(CFLAGS) $(WARN) -Iconsole/sdk examples/telemetry/main.c console/sdk/3dsmcp.c -o $@

build/selector-test: tests/selector.c build/payload.h console/manager/install.c console/manager/install.h build/monocypher.o $(HEADERS)
	mkdir -p build
	$(CC) $(CFLAGS) $(WARN) $(INCLUDE) -Ibuild -Iconsole/manager tests/selector.c console/manager/install.c build/monocypher.o -o $@
