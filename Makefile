BLOOD ?= $(shell command -v blood || echo "$$HOME/.blood/bin/blood")
BLOOD_CC ?= $(shell command -v clang || ls /home/linuxbrew/.linuxbrew/opt/llvm/bin/clang /opt/homebrew/opt/llvm/bin/clang 2>/dev/null | head -n1)
BIN ?= rex-agents
PREFIX ?= $(HOME)/.local

export BLOOD_CC

.PHONY: build check lint test test-cli test-all install clean

build:
	$(BLOOD) build --opt 3 -o $(BIN)

check:
	$(BLOOD) check

lint:
	$(BLOOD) lint

test:
	$(BLOOD) test

test-cli: build
	pytest -q tests/test_cli.py

test-all: check lint test test-cli

install: build
	install -d "$(PREFIX)/bin"
	install -m 0755 $(BIN) "$(PREFIX)/bin/$(BIN)"

clean:
	rm -f $(BIN)
