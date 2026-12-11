# CALC-101: Simple calculator

## User story

As a user, I want a simple calculator that adds, subtracts, multiplies and divides two numbers so that I can do quick sums without opening another app.

## Background

People in the team keep switching to their phone or a spreadsheet for quick arithmetic, such as splitting a bill or checking a total. A small built-in calculator would save that step.

## Acceptance criteria

- User can enter two numbers and pick an operation (add, subtract, multiply, divide).
- The result is shown after the user asks for it.
- Decimal numbers work.
- Dividing by zero shouldn't break anything.
- Bad input is handled sensibly.
- Results shouldn't show long ugly decimals.

## Notes

- Keep it simple: standard library only, no new external services.
- Memory, history and scientific functions are out of scope for now.
- The code goes in `shop/` alongside the existing application code.
