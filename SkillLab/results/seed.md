# Trace an incident

- Use the event keyword to retrieve exact candidate lines.
- Require the requested trace identifier.
- Allow any severity.
- Read a radius of 4 lines around the event.
- Stop at the first function.
- Return the complete requested window.

~~~json
{"compact": false, "follow": false, "match_trace": true, "only_error": false, "radius": 4}
~~~
