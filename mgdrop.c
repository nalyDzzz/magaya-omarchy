/* Xdnd proxy for one FreeRDP RemoteApp window. No mapped window, input
 * grabs or clipboard access. Closing stdin releases the target. */
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/Xutil.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static Display *display;
static Window target, proxy, source;
static Atom aware, proxy_atom, selection, uri, copy, result, enter, leave,
            position, drop, status, finished, types;

static Atom atom(const char *name) { return XInternAtom(display, name, False); }

/* A RemoteApp window may disappear between any two requests. */
static int ignore_error(Display *d, XErrorEvent *ev)
{
    (void)d;
    (void)ev;
    return 0;
}

static unsigned long property(Window w, Atom key, Atom type)
{
    Atom actual;
    int format;
    unsigned long n, left, value = 0;
    unsigned char *buf = NULL;
    if (XGetWindowProperty(display, w, key, 0, 1, False, type, &actual,
                           &format, &n, &left, &buf) == Success &&
        actual == type && format == 32 && n == 1)
        value = *(unsigned long *)buf;
    if (buf)
        XFree(buf);
    return value;
}

static int belongs_to(Window w, unsigned long pid)
{
    XClassHint hint = {0};
    if (!w || property(w, atom("_NET_WM_PID"), XA_CARDINAL) != pid ||
        !XGetClassHint(display, w, &hint))
        return 0;
    int ok = hint.res_name && strcmp(hint.res_name, "RAIL") == 0;
    XFree(hint.res_name);
    XFree(hint.res_class);
    return ok;
}

static void reply(Atom kind, int ok)
{
    XEvent e = {0};
    e.xclient.type = ClientMessage;
    e.xclient.window = source;
    e.xclient.message_type = kind;
    e.xclient.format = 32;
    e.xclient.data.l[0] = target;
    e.xclient.data.l[1] = ok | (kind == status ? 2 : 0);
    e.xclient.data.l[kind == status ? 4 : 2] = ok ? copy : None;
    XSendEvent(display, source, False, NoEventMask, &e);
    XFlush(display);
}

static int offers_files(const long *data)
{
    if (!(data[1] & 1))
        return (Atom)data[2] == uri || (Atom)data[3] == uri || (Atom)data[4] == uri;
    Atom actual;
    int format, ok = 0;
    unsigned long n, left;
    unsigned char *buf = NULL;
    if (XGetWindowProperty(display, source, types, 0, 256, False, XA_ATOM,
                           &actual, &format, &n, &left, &buf) == Success &&
        actual == XA_ATOM && format == 32)
        for (unsigned long i = 0; i < n; ++i)
            if (((Atom *)buf)[i] == uri)
                ok = 1;
    if (buf)
        XFree(buf);
    return ok;
}

static int receive_uri(Window requestor)
{
    Atom actual;
    int format, ok = 0;
    unsigned long n, left;
    unsigned char *buf = NULL;
    if (XGetWindowProperty(display, requestor, result, 0, 16384, True, AnyPropertyType,
                           &actual, &format, &n, &left, &buf) == Success &&
        format == 8 && actual == uri && !left && n && !memchr(buf, 0, n)) {
        /* NUL-delimit a complete drag, including multi-file lists. The
         * launcher validates it and obtains confirmation before any read. */
        ok = fwrite(buf, 1, n, stdout) == n && putchar(0) != EOF && !fflush(stdout);
    }
    if (buf)
        XFree(buf);
    return ok;
}

static void events(void)
{
    struct pollfd fds[] = {{ConnectionNumber(display), POLLIN, 0}, {0, POLLIN, 0}};
    int accept = 0, ready = 0;
    Window requestor = None;
    for (;;) {
        if (!XPending(display)) {
            int rc = poll(fds, 2, -1);
            if (rc < 0 || fds[1].revents || (fds[0].revents & (POLLERR | POLLHUP)))
                return;
            continue;
        }
        XEvent e;
        XNextEvent(display, &e);
        if (e.type == DestroyNotify && e.xdestroywindow.window == target)
            return;
        if (source && e.type == SelectionNotify && e.xselection.requestor == requestor &&
            e.xselection.selection == selection && e.xselection.target == uri) {
            ready = e.xselection.property == result;
            if (!ready)
                accept = 0;
        }
        if (e.type != ClientMessage || e.xclient.format != 32)
            continue;
        const long *data = e.xclient.data.l;
        Atom kind = e.xclient.message_type;
        if (kind == enter) {
            if (requestor)
                XDestroyWindow(display, requestor);
            requestor = None;
            ready = 0;
            source = (Window)data[0];
            accept = source && XGetSelectionOwner(display, selection) == source && offers_files(data);
            if (accept) {
                /* Capture the drag offer while it is current. Focus changes at
                 * button release can replace the XWayland selection. */
                requestor = XCreateSimpleWindow(display, DefaultRootWindow(display),
                                                0, 0, 1, 1, 0, 0, 0);
                XConvertSelection(display, selection, uri, result, requestor, CurrentTime);
                XFlush(display);
            }
        } else if (source && (Window)data[0] == source) {
            if (kind == leave) {
                if (requestor)
                    XDestroyWindow(display, requestor);
                requestor = None;
                source = None;
            } else if (kind == position)
                reply(status, accept);
            else if (kind == drop) {
                /* Ignore late replies that might describe the clipboard. */
                reply(finished, accept && ready && XGetSelectionOwner(display, selection) == source
                                && receive_uri(requestor));
                source = None;
            }
        }
    }
}

int main(int argc, char **argv)
{
    if (argc != 2 || !(display = XOpenDisplay(NULL)))
        return 1;
    XSetErrorHandler(ignore_error);
    Window root = DefaultRootWindow(display);
    unsigned long pid = strtoul(argv[1], NULL, 10);
    target = property(root, atom("_NET_ACTIVE_WINDOW"), XA_WINDOW);
    if (!pid || !belongs_to(target, pid))
        return 2;
    aware = atom("XdndAware");
    proxy_atom = atom("XdndProxy");
    selection = atom("XdndSelection");
    uri = atom("text/uri-list");
    copy = atom("XdndActionCopy");
    result = atom("_MG_DROP");
    enter = atom("XdndEnter");
    leave = atom("XdndLeave");
    position = atom("XdndPosition");
    drop = atom("XdndDrop");
    status = atom("XdndStatus");
    finished = atom("XdndFinished");
    types = atom("XdndTypeList");
    if (property(target, proxy_atom, XA_WINDOW) || property(target, aware, XA_ATOM))
        return 3;
    proxy = XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0);
    XSelectInput(display, target, StructureNotifyMask);
    unsigned long version = 5;
    for (int i = 0; i < 2; ++i) {
        Window w = i ? target : proxy;
        XChangeProperty(display, w, proxy_atom, XA_WINDOW, 32, PropModeReplace,
                        (unsigned char *)&proxy, 1);
        XChangeProperty(display, w, aware, XA_ATOM, 32, PropModeReplace,
                        (unsigned char *)&version, 1);
    }
    XFlush(display);
    events();
    if (property(target, proxy_atom, XA_WINDOW) == proxy) {
        XDeleteProperty(display, target, proxy_atom);
        XDeleteProperty(display, target, aware);
    }
    XCloseDisplay(display);
    return 0;
}
