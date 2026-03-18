#!/usr/bin/env bash
# Sample shell script fixture

set -euo pipefail

NAME="${1:-world}"

greet() {
    echo "Hello, $NAME!"
}

greet
