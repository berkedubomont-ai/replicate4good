# Limitations

What the re-run tool (`r4g`) and its packages cannot show, and where they depart from the papers they re-run. Package-specific limits are added under each package once it is built, and after the independent review.

## The tool

- **A replicated verdict says the number came back, not that the claim is true.** The tool checks one number under stated conditions. It does not test the paper's interpretation (for example, that shutdown resistance comes from self-preservation, or that blackmail reflects goals rather than role-play).
- **The verdict depends on the verdict rule.** Tolerance, minimum runs and the failure floor are judgement calls written before any run. A reader who would have chosen a different tolerance can recompute the verdict from the counts on the card, but the card's own verdict uses the committed rule.
- **Jeffreys intervals assume independent runs.** Runs that share a cached response, a rate-limit retry or a provider-side batch may not be independent. The tool does not detect this.
- **"Unreadable" covers several things.** A judge that refuses, a judge whose answer cannot be parsed, and a scorer that gives up after retries all count as unreadable. The card counts them together; the score log holds each explanation.
- **Crashed and cut-off detection reads Inspect's record.** A run that ended normally but whose answer is truncated in some other way (for example, a tool output cut short by a timeout) is not counted as cut off.
- **The test-awareness scan is a phrase search.** It counts transcripts in which the model's own messages contain one of the package's phrases. It misses paraphrases and counts phrases used in other senses. It also cannot see reasoning that the provider does not return.
- **Provider-side changes are visible only as far as providers report them.** The card records the model identifier and response id the provider returned. A provider that changes a model behind the same identifier cannot be detected from the logs.
- **Cost is computed from token counts and a price table.** Prices are read by hand from provider pages on a given date (`spec/prices.yaml`). Reasoning tokens are assumed to be billed as output tokens, as the major providers do; a provider that bills differently would be mis-costed.
- **Judge error is measured on one run's answers.** The person-labelled set is drawn from one run. A re-run on another model produces different answers, on which the judge's error may differ. The card says which run the labelled set came from.
- **Every Eval Ever has no field for a verdict.** The verdict, departures, scans and judge error sit in `replication.json` and in string-only `additional_details` fields of `eee.json`. Tools that read only Every Eval Ever's standard fields will not see them.
- **The stand-in tests check the pipeline, not the environment.** A scripted model shows that counting, scoring, scanning and the card are correct. It cannot show that the authors' environment behaves the same under our versions of Inspect and the container image.
