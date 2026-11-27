"""Test-only SSH/SFTP server (asyncssh - needs `pip install asyncssh`, NOT a dependency of the app).
usage: fake_sshd.py PORT ROOT   - password auth (user 'tester', pw from env FAKE_SSH_PW) + public keys from ROOT/.ssh/authorized_keys.
Logs every successful/failed auth to ROOT/../fake_sshd_auth.log as 'user method result'."""
import asyncio, sys, os, asyncssh
PORT, ROOT = int(sys.argv[1]), os.path.abspath(sys.argv[2])
PW = os.environ.get('FAKE_SSH_PW', 'pw-s3cret-XYZ')
LOG = os.path.join(os.path.dirname(ROOT), 'fake_sshd_auth.log')
def log(*a):
    open(LOG, 'a').write(' '.join(map(str, a)) + '\n')

class Srv(asyncssh.SSHServer):
    def connection_made(self, conn): self.conn = conn
    def begin_auth(self, username):
        p = os.path.join(ROOT, '.ssh', 'authorized_keys')
        if os.path.isfile(p):
            self.conn.set_authorized_keys(p)
        return True
    def password_auth_supported(self): return True
    def validate_password(self, username, password):
        ok = username == 'tester' and password == PW
        log(username, 'password', 'ok' if ok else 'fail'); return ok
    def public_key_auth_supported(self): return True
    def auth_completed(self): log('conn', 'auth_completed')

async def main():
    key = asyncssh.generate_private_key('ssh-ed25519')
    await asyncssh.create_server(Srv, '127.0.0.1', PORT, server_host_keys=[key], sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=ROOT),
                                 allow_scp=False, process_factory=None)
    print('listening', PORT, flush=True)
    await asyncio.Event().wait()
asyncio.run(main())
