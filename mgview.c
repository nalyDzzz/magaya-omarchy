/* FreeRDP 3 dynamic virtual channel adapter. The unprivileged launcher handles
 * file policy and viewing. No user data is written or executed by this library. */
#include <freerdp/dvc.h>
#include <winpr/stream.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <pthread.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    IWTSPlugin iface;
    IWTSListenerCallback callback;
    IWTSListener *listeners[2];
} Plugin;

typedef struct {
    IWTSVirtualChannelCallback iface;
    IWTSVirtualChannel *channel;
    int fd;
    pthread_t writer;
    int self_closed;
} Connection;

/* One writer per DVC. A drop can initiate a transfer while the server is idle.
 * SOCK_SEQPACKET keeps acknowledgements and file chunks separate. */
static void *write_packets(void *arg)
{
    Connection *conn = arg;
    BYTE packet[65535];
    for (;;) {
        ssize_t n = recv(conn->fd, packet, sizeof(packet), MSG_TRUNC);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 5 || n > (ssize_t)sizeof(packet))
            break;
        UINT status = conn->channel->Write(conn->channel, (ULONG)n, packet, NULL);
        if (conn->self_closed || status)
            break;
    }
    shutdown(conn->fd, SHUT_RDWR);
    if (conn->self_closed) {
        pthread_detach(pthread_self());
        close(conn->fd);
        free(conn);
    }
    return NULL;
}

static UINT receive(IWTSVirtualChannelCallback *iface, wStream *stream)
{
    Connection *conn = (Connection *)iface;
    size_t size = Stream_GetRemainingLength(stream);
    const BYTE *data = Stream_Pointer(stream);
    if (size >= 5 && size <= 65535 &&
        send(conn->fd, data, size, MSG_NOSIGNAL) != (ssize_t)size)
        shutdown(conn->fd, SHUT_RDWR);
    return 0;
}

static UINT on_close(IWTSVirtualChannelCallback *iface)
{
    Connection *conn = (Connection *)iface;
    /* FreeRDP can call OnClose synchronously from a failed Write. */
    if (pthread_equal(conn->writer, pthread_self())) {
        conn->self_closed = 1;
        return 0;
    }
    shutdown(conn->fd, SHUT_RDWR);
    pthread_join(conn->writer, NULL);
    close(conn->fd);
    free(conn);
    return 0;
}

static UINT on_connection(IWTSListenerCallback *listener, IWTSVirtualChannel *channel,
                          BYTE *data, BOOL *accept, IWTSVirtualChannelCallback **result)
{
    (void)listener;
    (void)data;
    *accept = FALSE;
    const char *path = getenv("MAGAYA_VIEW_SOCKET");
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (!path || *path != '/' || strlen(path) >= sizeof(addr.sun_path))
        return 0;
    memcpy(addr.sun_path, path, strlen(path) + 1);
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return 0;
    struct timeval timeout = {.tv_sec = 20};
    if (setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) ||
        connect(fd, (const struct sockaddr *)&addr, sizeof(addr)) ||
        send(fd, "MG2", 3, MSG_NOSIGNAL) != 3) {
        close(fd);
        return 0;
    }
    Connection *conn = calloc(1, sizeof(*conn));
    if (!conn) {
        close(fd);
        return 0;
    }
    conn->fd = fd;
    conn->channel = channel;
    conn->iface.OnDataReceived = receive;
    conn->iface.OnClose = on_close;
    if (pthread_create(&conn->writer, NULL, write_packets, conn)) {
        close(fd);
        free(conn);
        return 0;
    }
    *result = &conn->iface;
    *accept = TRUE;
    return 0;
}

static UINT initialize(IWTSPlugin *iface, IWTSVirtualChannelManager *manager)
{
    Plugin *plugin = (Plugin *)iface;
    const char *names[] = {"DVCSupportComm", "DVCSendFile"};
    plugin->callback.OnNewChannelConnection = on_connection;
    for (size_t i = 0; i < 2; i++) {
        UINT result = manager->CreateListener(manager, names[i], 0, &plugin->callback,
                                              &plugin->listeners[i]);
        if (result)
            return result;
    }
    return 0;
}

static UINT terminate(IWTSPlugin *iface)
{
    free(iface);
    return 0;
}

UINT VCAPITYPE DVCPluginEntry(IDRDYNVC_ENTRY_POINTS *entry)
{
    Plugin *plugin = calloc(1, sizeof(*plugin));
    if (!plugin)
        return ERROR_NOT_ENOUGH_MEMORY;
    plugin->iface.Initialize = initialize;
    plugin->iface.Terminated = terminate;
    UINT status = entry->RegisterPlugin(entry, "mgview", &plugin->iface);
    if (status)
        free(plugin);
    return status;
}
