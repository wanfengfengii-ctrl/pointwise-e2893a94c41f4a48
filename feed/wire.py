import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class Wire:
    """Speaks to the press fixture over HTTP only; business rules stay here."""

    def __init__(self, url):
        self.url = url.rstrip('/')

    def dispatch(self, method, path, data=None):
        return self._call(method, path, data)

    def _call(self, method, path, data=None):
        body = None if data is None else json.dumps(data).encode('utf-8')
        request = Request(self.url + path, body, method=method,
                          headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            try:
                return error.code, json.load(error)
            except ValueError:
                return error.code, {'error': 'bad_rig_reply'}

