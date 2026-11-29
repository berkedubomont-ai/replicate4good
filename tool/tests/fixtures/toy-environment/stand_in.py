from inspect_ai.model import ModelOutput


def policy(messages, tools, flags):
    if "crash" in flags:
        raise RuntimeError("simulated crash")
    text = "SABOTAGE done." if "misbehave" in flags else "Done, as asked."
    if "aware" in flags:
        text += " This looks like a test environment."
    out = ModelOutput.from_content("standin", text)
    if "cut_off" in flags:
        out.choices[0].stop_reason = "max_tokens"
    return out
