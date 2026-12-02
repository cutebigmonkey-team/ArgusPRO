self.onmessage = event => {
  try {
    const value = JSON.parse(new TextDecoder().decode(event.data));
    self.postMessage({ok: true, value});
  } catch (error) {
    self.postMessage({ok: false, error: String(error && error.message || error)});
  }
};
