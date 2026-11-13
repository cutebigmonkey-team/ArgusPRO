export function refreshInterval(config={}) {
  const value=config?.refreshIntervalMs;
  return Number.isSafeInteger(value) && value>=1000 && value<=60000 ? value : 7000;
}
