/* FreeRDP 3 dynamic virtual channel adapter. The unprivileged launcher handles
 * file policy and viewing. No user data is written or executed by this library. */
#include <freerdp/dvc.h>
#include <winpr/stream.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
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
} Connection;

static UINT receive(IWTSVirtualChannelCallback *iface, wStream *stream)
{
    Connection *conn = (Connection *)iface;
    size_t size = Stream_GetRemainingLength(stream);
    const BYTE *data = Stream_Pointer(stream);
    BYTE ack[5] = {size ? data[0] : 0, 30, 0, 0, 0};
    BYTE reply[1024];
    ssize_t count = 0;
    if (conn->fd >= 0 && size >= 8 && size <= 65535) {
        if (send(conn->fd, data, size, MSG_NOSIGNAL) == (ssize_t)size &&
            (count = recv(conn->fd, reply, sizeof(reply), MSG_TRUNC)) >= 4 &&
            count <= (ssize_t)sizeof(reply)) {
            memcpy(ack + 1, reply, 4);
        } else {
            close(conn->fd);
            conn->fd = -1;
            count = 0;
        }
    }
    UINT status = conn->channel->Write(conn->channel, sizeof(ack), ack, NULL);
    /* Save dialog completion follows its acknowledgement on the same DVC. */
    if (!status && ack[0] == 14 && count >= 13 && reply[4] == 15)
        status = conn->channel->Write(conn->channel, (ULONG)(count - 4), reply + 4, NULL);
    return status;
}

static UINT on_close(IWTSVirtualChannelCallback *iface)
{
    Connection *conn = (Connection *)iface;
    if (conn->fd >= 0)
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
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) ||
        connect(fd, (const struct sockaddr *)&addr, sizeof(addr))) {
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
