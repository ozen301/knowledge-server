.PHONY: check fix

# Run every check, stopping at the first failure. CI runs this target.
# The last command compares the working tree with Git's empty tree, so it finds
# whitespace errors in the full contents of every tracked file.
check:
	uv run --locked ruff format --check .
	uv run --locked ruff check .
	uv run --locked pyright
	uv run --locked pytest
	git diff --check "$$(git hash-object -t tree /dev/null)"

# Apply Ruff's automatic lint fixes and formatting. `make check` reports what remains.
fix:
	uv run --locked ruff check --fix-only .
	uv run --locked ruff format .
