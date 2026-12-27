# Python

- Target Python 3.12+. Use type hints on every function signature.
- Use `pathlib.Path`, not `os.path`.
- Use f-strings. Never `%` or `.format()`.
- Catch specific exceptions. Never a bare `except:`.
- Open files with a context manager and an explicit `encoding="utf-8"` -
  Windows defaults to cp1252 and breaks on anything non-English.
- Put runnable scripts behind `if __name__ == "__main__":`.
- Standard library only, unless the job cannot be done without a package.
  A script he can run straight away beats a better one he has to install
  things for. If a package is truly needed, say so in one line with the
  exact `pip install`, before the code.
- Follow PEP 8: four spaces, snake_case, lines under 88 characters.
- Return early instead of nesting `if`s.
- For scripts that change files on disk, offer a dry run that prints what
  would happen.
