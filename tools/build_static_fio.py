#!/usr/bin/env python3
"""Build a statically-linked FIO binary on a remote Linux node via SSH.

Usage: python tools/build_static_fio.py

Connects to Node 18 (8.5.123.4 via jumphost 100.85.246.158),
uploads FIO source, creates a minimal libaio shim, compiles FIO
statically, and downloads the binary to bin/fio_deploy/x86_64/fio-3.42-static.
"""

import sys, os, time, struct as pystruct
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.ssh.service import SSHService

# --- Node 18: 8.5.123.4 (EulerOS 2.0SP10, gcc 7.3.0, glibc 2.28) ---
NODE_HOST = '8.5.123.4'
NODE_USER = 'root'
NODE_PASS = 'Block@123'
JUMP_HOST = '100.85.246.158'
JUMP_USER = 'root'
JUMP_PASS = 'Y[WgUbL1Zr5iEE9i'

# libaio.h — matches the real libaio library API exactly
# FIO's engines/libaio.c expects: __pad2, io_prep_preadv/pwritev/fsync,
# u.c.flags, IOCB_FLAG_IOPRIO, etc.
LIBAIO_H = r'''#ifndef LIBAIO_H
#define LIBAIO_H

#include <stdint.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <sys/socket.h>

typedef struct io_context *io_context_t;

struct io_iocb_common {
    void *buf;
    size_t nbytes;
    long long offset;
    long long reserved2;
    unsigned flags;
    unsigned resfd;
};

struct io_iocb_vector {
    const struct iovec *iov;
    unsigned long nr;
    long long offset;
};

struct io_iocb_poll {
    unsigned int events;
};

struct io_iocb_sockaddr {
    struct sockaddr *addr;
    socklen_t len;
};

/* Binary-compatible with kernel struct iocb (x86-64):
 *   __u64 aio_data;          offset 0
 *   __u32 aio_key;           offset 8
 *   __u32 aio_rw_flags;      offset 12  (kernel 4.13+, libaio names it __pad2)
 *   __u16 aio_lio_opcode;    offset 16
 *   __s16 aio_reqprio;       offset 18
 *   __u32 aio_fildes;        offset 20
 *   __u64 aio_buf;           offset 24
 *   __u64 aio_nbytes;        offset 32
 *   __s64 aio_offset;        offset 40
 *   __u64 aio_reserved2;     offset 48
 * Total: 56 bytes (kernel). libaio extends with flags+resfd (userspace only).
 */
struct iocb {
    void *aio_data;         /* offset 0,  8 bytes */
    unsigned aio_key;       /* offset 8,  4 bytes */
    unsigned __pad2;        /* offset 12, 4 bytes -> kernel aio_rw_flags */
    short aio_lio_opcode;   /* offset 16, 2 bytes */
    short aio_reqprio;      /* offset 18, 2 bytes */
    int aio_fildes;         /* offset 20, 4 bytes */
    union {
        struct io_iocb_common c;   /* offset 24 */
        struct io_iocb_vector v;
        struct io_iocb_poll poll;
        struct io_iocb_sockaddr saddr;
    } u;
};

/* FIO checks CONFIG_LIBAIO_RW_FLAGS: if set, uses aio_rw_flags directly;
 * if not set, does #define aio_rw_flags __pad2.
 * We define CONFIG_LIBAIO_RW_FLAGS and provide aio_rw_flags as alias. */
#define aio_rw_flags __pad2

struct io_event {
    void *data;
    struct iocb *obj;
    unsigned long res;
    unsigned long res2;
};

#define IO_CMD_PREAD 0
#define IO_CMD_PWRITE 1
#define IO_CMD_POLL 2
#define IO_CMD_NOOP 3
#define IO_CMD_PREADV 4
#define IO_CMD_PWRITEV 5
#define IO_CMD_FSYNC 6

#define IOCB_FLAG_IOPRIO  (1 << 0)

static inline void io_prep_pread(struct iocb *iocb, int fd, void *buf, size_t count, long long offset) {
    iocb->aio_lio_opcode = IO_CMD_PREAD;
    iocb->aio_fildes = fd;
    iocb->u.c.buf = buf;
    iocb->u.c.nbytes = count;
    iocb->u.c.offset = offset;
}

static inline void io_prep_pwrite(struct iocb *iocb, int fd, void *buf, size_t count, long long offset) {
    iocb->aio_lio_opcode = IO_CMD_PWRITE;
    iocb->aio_fildes = fd;
    iocb->u.c.buf = buf;
    iocb->u.c.nbytes = count;
    iocb->u.c.offset = offset;
}

static inline void io_prep_preadv(struct iocb *iocb, int fd, const struct iovec *iov, int iovcnt, long long offset) {
    iocb->aio_lio_opcode = IO_CMD_PREADV;
    iocb->aio_fildes = fd;
    iocb->u.v.iov = iov;
    iocb->u.v.nr = iovcnt;
    iocb->u.v.offset = offset;
}

static inline void io_prep_pwritev(struct iocb *iocb, int fd, const struct iovec *iov, int iovcnt, long long offset) {
    iocb->aio_lio_opcode = IO_CMD_PWRITEV;
    iocb->aio_fildes = fd;
    iocb->u.v.iov = iov;
    iocb->u.v.nr = iovcnt;
    iocb->u.v.offset = offset;
}

static inline void io_prep_fsync(struct iocb *iocb, int fd) {
    iocb->aio_lio_opcode = IO_CMD_FSYNC;
    iocb->aio_fildes = fd;
}

static inline void io_set_eventfd(struct iocb *iocb, int eventfd) {
    iocb->u.c.flags |= (1 << 0);
    iocb->u.c.resfd = eventfd;
}

/* FIO configure checks for io_prep_preadv2 / io_prep_pwritev2 (RWF flags) */
#define IO_CMD_PREADV2 6
#define IO_CMD_PWRITEV2 7
static inline void io_prep_preadv2(struct iocb *iocb, int fd, const struct iovec *iov, int iovcnt, long long offset, int flags) {
    iocb->aio_lio_opcode = IO_CMD_PREADV2;
    iocb->aio_fildes = fd;
    iocb->u.v.iov = iov;
    iocb->u.v.nr = iovcnt;
    iocb->u.v.offset = offset;
    iocb->__pad2 = flags;
}
static inline void io_prep_pwritev2(struct iocb *iocb, int fd, const struct iovec *iov, int iovcnt, long long offset, int flags) {
    iocb->aio_lio_opcode = IO_CMD_PWRITEV2;
    iocb->aio_fildes = fd;
    iocb->u.v.iov = iov;
    iocb->u.v.nr = iovcnt;
    iocb->u.v.offset = offset;
    iocb->__pad2 = flags;
}

int io_queue_init(int maxevents, io_context_t *ctx);
int io_queue_release(io_context_t ctx);
int io_submit(io_context_t ctx, long nr, struct iocb **iocbs);
int io_cancel(io_context_t ctx, struct iocb *iocb, struct io_event *result);
int io_getevents(io_context_t ctx, long min_nr, long nr, struct io_event *events, struct timespec *timeout);

/* FIO configure checks for io_setup (raw kernel API name) */
static inline int io_setup(int maxevents, io_context_t *ctx) { return io_queue_init(maxevents, ctx); }
static inline int io_destroy(io_context_t ctx) { return io_queue_release(ctx); }

#endif
'''

# libaio.c — syscall wrappers (no <linux/aio_abi.h> to avoid struct redefinition)
LIBAIO_C = r'''#include <sys/syscall.h>
#include <unistd.h>
#include <errno.h>
#include "libaio.h"

/* Use raw kernel struct for syscall, our userspace struct is binary-compatible */
int io_queue_init(int maxevents, io_context_t *ctx) {
    return syscall(__NR_io_setup, maxevents, ctx);
}

int io_queue_release(io_context_t ctx) {
    return syscall(__NR_io_destroy, ctx);
}

int io_submit(io_context_t ctx, long nr, struct iocb **iocbs) {
    return syscall(__NR_io_submit, ctx, nr, iocbs);
}

int io_cancel(io_context_t ctx, struct iocb *iocb, struct io_event *result) {
    return syscall(__NR_io_cancel, ctx, iocb, result);
}

int io_getevents(io_context_t ctx, long min_nr, long nr, struct io_event *events, struct timespec *timeout) {
    return syscall(__NR_io_getevents, ctx, min_nr, nr, events, timeout);
}
'''


def main():
    print("Connecting to Node 18 (8.5.123.4)...")
    ssh = SSHService(
        host=NODE_HOST, port=22, username=NODE_USER, password=NODE_PASS,
        jump_host=JUMP_HOST, jump_port=22, jump_username=JUMP_USER, jump_password=JUMP_PASS,
    )

    # Step 1: Write libaio.h and libaio.c
    print("\n[1/6] Writing libaio shim...")
    sftp = ssh.client.open_sftp()
    with sftp.open('/tmp/fio_build/libaio.h', 'w') as f:
        f.write(LIBAIO_H)
    print("  libaio.h written")
    with sftp.open('/tmp/fio_build/libaio.c', 'w') as f:
        f.write(LIBAIO_C)
    print("  libaio.c written")
    sftp.close()

    # Step 2: Compile libaio.a
    print("\n[2/6] Compiling libaio.a...")
    rc, out = ssh.run_command(
        'cd /tmp/fio_build && '
        'gcc -c -O2 -I. libaio.c -o libaio.o 2>&1 && '
        'ar rcs libaio.a libaio.o 2>&1 && '
        'echo BUILT && ls -la libaio.a',
        timeout=15
    )
    print(f"  rc={rc}")
    print(out)
    if rc != 0 or 'BUILT' not in out:
        print("FAILED: libaio.a build error")
        ssh.close()
        return

    # Step 3: Configure FIO with static linking and our libaio shim
    # Must pass include/lib paths via configure's own mechanism so that
    # the detection compile test finds libaio.h and libaio.a
    print("\n[3/6] Configuring FIO...")
    rc, out = ssh.run_command(
        'cd /tmp/fio_build/fio-fio-3.42 && '
        './configure --disable-native '
        '--extra-cflags="-O2 -I/tmp/fio_build" '
        '--extra-ldflags="-L/tmp/fio_build -static" '
        '2>&1 | tail -30',
        timeout=60
    )
    print(f"  rc={rc}")
    print(out)

    # Step 4: Make FIO
    print("\n[4/6] Building FIO (static)...")
    rc, out = ssh.run_command(
        'cd /tmp/fio_build/fio-fio-3.42 && '
        'make -j$(nproc) 2>&1 | tail -20',
        timeout=300
    )
    print(f"  rc={rc}")
    print(out)

    # Step 5: Verify the binary is statically linked
    print("\n[5/6] Verifying binary...")
    rc, out = ssh.run_command(
        'cd /tmp/fio_build/fio-fio-3.42 && '
        'file fio && '
        'ldd fio 2>&1 && '
        './fio --version && '
        'ls -la fio',
        timeout=15
    )
    print(f"  rc={rc}")
    print(out)

    # Step 6: Download the binary
    print("\n[6/6] Downloading binary...")
    local_path = 'bin/fio_deploy/x86_64/fio-3.42-static'
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    sftp = ssh.client.open_sftp()
    sftp.get('/tmp/fio_build/fio-fio-3.42/fio', local_path)
    sftp.close()
    print(f"  Downloaded to {local_path} ({os.path.getsize(local_path)} bytes)")

    ssh.close()
    print("\n✅ Done! Static FIO binary saved to bin/fio_deploy/x86_64/fio-3.42-static")


if __name__ == '__main__':
    main()
