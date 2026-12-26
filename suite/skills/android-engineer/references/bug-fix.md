# Fixing a bug

1. **Reproduce.** Get the exact failure: stack trace, failing test, or steps. If you cannot reproduce
   it, say so before you change anything.
2. **Find the cause** with `android-debugging`. State it in one sentence and point to the line.
3. **Write a failing test** that reproduces it, and see it fail for the right reason. If the bug
   cannot be tested automatically, record the manual steps.
4. **Fix the cause** with the smallest change that does it. Look for the same mistake nearby; report
   other places instead of widening the change unasked.
5. **Verify.** The new test passes, and so do the tests of the changed module and its dependents.
6. **Review and report** as described in the main skill, including the cause and why no test caught it.
