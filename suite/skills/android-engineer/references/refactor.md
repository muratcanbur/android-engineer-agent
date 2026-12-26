# Refactoring

1. **State the goal and what must not change**: public API, behaviour, persisted data, performance.
2. **Map the usages.** Find every call site, including other modules, flavors, tests, XML and
   reflection.
3. **Check the safety net.** If the behaviour has no tests, add tests that pin it down before you
   move code.
4. **Move in small steps** that each compile and pass the tests. Keep moves and renames apart from
   logic changes.
5. **Do not fix behaviour on the way.** Report bugs you find.
6. **Verify** all modules that use the code. Changing an existing test's expectations means that
   behaviour changed: stop and check that this was intended.
7. **Review and report** as described in the main skill.
