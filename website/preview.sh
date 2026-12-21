#!/usr/bin/env bash

set -e

cd "$(dirname "$0")/.."

uv run --no-project --with-editable ../Websitize \
    websitize build --config website/websitize.yml \
    serve --config website/websitize.yml \
    --open-browser