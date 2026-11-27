# Review a migration change

Use the regression cases in [tests/test_migration.py](../tests/test_migration.py).

Preview the migration on a disposable project. Inspect the intended root and source hashes. Change a source between preview and apply and confirm GEM blocks the write. With a fresh preview, apply the change, build the index and roll back. Check that the source tree matches its starting contents.

Repeat with an edited managed record and with an unrelated file under the local state directory. Both rollback attempts must surface the conflict and preserve the file. Exercise the same project with a fresh process before enrolling a real repository.
