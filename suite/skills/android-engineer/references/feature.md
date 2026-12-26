# Building a feature

1. **Scope.** Write down what is in, what is out and what is unclear. Settle open questions that
   change the design before you write code.
2. **Explore.** Trace the closest existing feature from screen to data source and its tests. Note how
   it handles state, errors, dependency injection and navigation. That is your template.
3. **Acceptance criteria.** Number them (`AC-1`, `AC-2`, ...). Each is one observable statement with
   the test or command that proves it. Include the unhappy paths: loading, empty, error, offline,
   rotation, process death.
4. **Design.** Decide where each class lives, the shape of the state, which files change, and what is
   new to the project. Show the user the plan if it adds a module, dependency, permission or table,
   or if there is more than one sensible design.
5. **Build bottom-up**: data, then state holder, then UI, with tests at each layer. Compile often.
6. **Verify** every criterion. One without a test or an observed result is not done; report it as not
   verified.
7. **Review and report** as described in the main skill.
