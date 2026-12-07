// TCP forwarder for ./dev e2e's isolated browser (item 43f). Chrome on the host network drops
// every request in flight with ERR_NETWORK_CHANGED whenever any container starts or stops (each
// adds or removes a host interface), so parallel lanes broke each other's e2e runs. Chrome now
// runs in its own network namespace on the stack's network; this listens there on the same
// 127.0.0.1 ports the stack publishes on the host, so the URLs, cookies and the mock provider's
// issuer stay exactly as they are, and passes each connection to the service behind it.
//
//   node forward.mjs <port>=<host>:<port> ...
import net from "node:net";

for (const spec of process.argv.slice(2)) {
  const [listen, target] = spec.split("=");
  const [host, port] = target.split(":");
  net
    .createServer((client) => {
      // Resolved per connection: a target may start later (the PWA check's server).
      const upstream = net.connect(Number(port), host);
      client.pipe(upstream).pipe(client);
      const close = () => {
        client.destroy();
        upstream.destroy();
      };
      client.on("error", close);
      upstream.on("error", close);
    })
    .listen(Number(listen), "127.0.0.1");
}
console.log(`forwarding ${process.argv.slice(2).join(" ")}`);
