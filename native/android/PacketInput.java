import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.util.UUID;

/**
 * Per-device, stdin-only companion. Compiled with the JDK and D8, using the
 * Android framework already present in the guest (API 23, 24 or 30+).
 */
public final class PacketInput {
    private static Object input, layout;
    private static Method inject, events;
    private static int api;

    private static void start() throws Exception {
        api = Class.forName("android.os.Build$VERSION").getField("SDK_INT").getInt(null);
        Class<?> looper = Class.forName("android.os.Looper");
        if (looper.getMethod("myLooper").invoke(null) == null) {
            looper.getMethod("prepare").invoke(null);
        }
        Class<?> manager = Class.forName(api>=34 ? "android.hardware.input.InputManagerGlobal"
                                                    : "android.hardware.input.InputManager");
        input = manager.getMethod("getInstance").invoke(null);
        inject = manager.getMethod("injectInputEvent",Class.forName("android.view.InputEvent"),int.class);
        Class<?> map = Class.forName("android.view.KeyCharacterMap");
        layout = map.getMethod("load",int.class).invoke(null,-1);
        events = map.getMethod("getEvents",char[].class);
    }

    private static void emit(Object event) throws Exception {
        if (!Boolean.TRUE.equals(inject.invoke(input,event,2))) {
            throw new IllegalStateException("key rejected");
        }
    }

    private static void key(int code, int meta) throws Exception {
        long now = (Long)Class.forName("android.os.SystemClock").getMethod("uptimeMillis").invoke(null);
        for (int action : new int[]{0,1}) {
            emit(Class.forName("android.view.KeyEvent").getConstructor(
                long.class,long.class,int.class,int.class,int.class,int.class,int.class,
                int.class,int.class,int.class).newInstance(now,now,action,code,0,meta,-1,0,0,0x101));
        }
    }

    private static Object clipboard(Object service, String operation, Object value) throws Exception {
        Class<?> clip = Class.forName("android.content.ClipData");
        Class<?> iface = Class.forName("android.content.IClipboard");
        boolean set = operation.equals("setPrimaryClip");
        String pkg = "com.android.shell";
        if (api >= 34) {
            if (set) return iface.getMethod(operation,clip,String.class,String.class,int.class,int.class)
                .invoke(service,value,pkg,null,0,0);
            return iface.getMethod(operation,String.class,String.class,int.class,int.class)
                .invoke(service,pkg,null,0,0);
        }
        if (api >= 31) {
            if (set) return iface.getMethod(operation,clip,String.class,String.class,int.class)
                .invoke(service,value,pkg,null,0);
            return iface.getMethod(operation,String.class,String.class,int.class)
                .invoke(service,pkg,null,0);
        }
        if (api == 30) {
            if (set) return iface.getMethod(operation,clip,String.class,int.class).invoke(service,value,pkg,0);
            return iface.getMethod(operation,String.class,int.class).invoke(service,pkg,0);
        }
        if (set) return iface.getMethod(operation,clip,String.class).invoke(service,value,pkg);
        return iface.getMethod(operation,String.class).invoke(service,pkg);
    }

    private static Object plain(String label, String value) throws Exception {
        return Class.forName("android.content.ClipData")
            .getMethod("newPlainText",CharSequence.class,CharSequence.class)
            .invoke(null,label,value);
    }

    // Android's virtual hardware key map has no CJK glyphs. For committed
    // Unicode use Android's standard Paste command. Nothing leaves the guest.
    private static void paste(String text) throws Exception {
        Object binder = Class.forName("android.os.ServiceManager").getMethod("getService",String.class)
            .invoke(null,"clipboard");
        Object service = Class.forName("android.content.IClipboard$Stub")
            .getMethod("asInterface",Class.forName("android.os.IBinder")).invoke(null,binder);
        String label = "PacketEmu-" + UUID.randomUUID();
        Object clip = plain(label,text);
        Method description = clip.getClass().getMethod("getDescription");
        Object info = description.invoke(clip);
        if (api >= 33) {
            Class<?> bundle = Class.forName("android.os.PersistableBundle");
            Object flags = bundle.getConstructor().newInstance();
            Method flag = bundle.getMethod("putBoolean",String.class,boolean.class);
            flag.invoke(flags,"android.content.extra.IS_SENSITIVE",true);
            flag.invoke(flags,"com.android.systemui.SUPPRESS_CLIPBOARD_OVERLAY",true);
            info.getClass().getMethod("setExtras",bundle).invoke(info,flags);
        }
        Object previous = clipboard(service,"getPrimaryClip",null);
        clipboard(service,"setPrimaryClip",clip);
        try {
            key(279,0); // KEYCODE_PASTE
            // WebView reads the clip asynchronously after Android acknowledges the
            // key. Keep this device's input queue ordered until that read finishes.
            Thread.sleep(150);
        } finally {
            // Never overwrite a newer copy made by the user or the application.
            Object current = clipboard(service,"getPrimaryClip",null);
            if (current != null && label.equals(info.getClass().getMethod("getLabel")
                    .invoke(description.invoke(current)))) {
                if (previous == null && api >= 30) clipboard(service,"clearPrimaryClip",null);
                else clipboard(service,"setPrimaryClip",previous == null ? plain("","") : previous);
            }
        }
    }

    private static void text(String encoded) throws Exception {
        byte[] bytes = (byte[])Class.forName("android.util.Base64")
            .getMethod("decode",String.class,int.class).invoke(null,encoded,2);
        String value = new String(bytes,"UTF-8");
        // Multi-line pasted text must not trigger Enter or submit a form.
        if (value.matches("[ -~]{1,32}")) {
            Object[] keys = (Object[])events.invoke(layout,(Object)value.toCharArray());
            if (keys != null) {
                for (Object k:keys) emit(k);
                return;
            }
        }
        paste(value);
    }

    public static void main(String[] args) throws Exception {
        start();
        Method command = api >= 30 ? null : Class.forName("com.android.commands.input.Input")
            .getMethod("main",String[].class);
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in,"UTF-8"));
        System.out.println("PE_READY");
        String line;
        while ((line = reader.readLine()) != null) {
            try {
                if (line.startsWith("text ") && line.length() <= 22000) {
                    text(line.substring(5));
                } else if (line.matches("button [0-9]{1,3} (0|4096)")) {
                    String[] parts = line.split(" ");
                    key(Integer.parseInt(parts[1]),Integer.parseInt(parts[2]));
                } else if (command != null && line.matches("(?:tap|swipe|keyevent)(?: [0-9]{1,5}){1,5}")) {
                    command.invoke(null,(Object)line.split(" "));
                } else {
                    System.out.println("PE_REJECT");
                    continue;
                }
                System.out.println("PE_OK");
            } catch (Exception error) {
                // Do not echo text or exception messages to screen or log.
                System.out.println("PE_ERROR");
            }
        }
    }
}
