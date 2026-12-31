# Trace an incident

- Use the event keyword to retrieve exact candidate lines.
- Require the requested trace identifier.
- Require ERROR severity.
- Read a radius of 16 lines around the event.
- Follow local calls to a terminal raise.
- Return only matching frames, keeping their line references.

~~~json
{"compact": true, "follow": true, "match_trace": true, "only_error": true, "radius": 16}
~~~
