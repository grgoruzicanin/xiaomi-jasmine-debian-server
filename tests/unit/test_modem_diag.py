import errno
import socket
import struct

import pytest
from phonectl import modem_diag


def test_announcement_is_a_qrtr_new_server_packet():
    assert struct.unpack("<5I", modem_diag.announcement(2, 1, 77)) == (4, 4097, 2, 1, 77)


@pytest.mark.parametrize("code, fatal", [(errno.ENETRESET, False), (errno.EBADF, True)])
def test_a_modem_restart_does_not_end_the_service(code, fatal):
    class Sock:
        def recv(self, n):
            raise OSError(code, "x")
    if fatal:
        with pytest.raises(OSError):
            modem_diag.discard(Sock())
    else:
        modem_diag.discard(Sock())


def test_received_data_is_dropped():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    a.send(b"x" * 4000)
    assert modem_diag.discard(b) is None
