// Between Java and the app in Blood: Orders.take(byte[]), and the methods of Quiet.
#include <jni.h>
#include <stddef.h>
#include <stdint.h>

// In android.blood.
extern uint64_t vtodo_quiet_open(void);
extern bool vtodo_quiet_close(uint64_t handle);
extern void vtodo_quiet_hear(uint64_t handle, int32_t what, const uint8_t *data, size_t len);

static JavaVM *java;
static jclass orders;
static jmethodID take;

static jlong quiet_open(JNIEnv *env, jclass c) {
    (void)env, (void)c;
    return (jlong)vtodo_quiet_open();
}

static void quiet_close(JNIEnv *env, jclass c, jlong handle) {
    (void)env, (void)c;
    vtodo_quiet_close((uint64_t)handle);
}

static void quiet_hear(JNIEnv *env, jclass c, jlong handle, jint what, jbyteArray data) {
    (void)c;
    jbyte *bytes = (*env)->GetByteArrayElements(env, data, NULL);
    if (!bytes) return;
    vtodo_quiet_hear((uint64_t)handle, what, (const uint8_t *)bytes, (size_t)(*env)->GetArrayLength(env, data));
    (*env)->ReleaseByteArrayElements(env, data, bytes, JNI_ABORT);
}

int32_t vtodo_register(uint64_t vm) {
    JNIEnv *env = NULL;
    java = (JavaVM *)(uintptr_t)vm;
    if ((*java)->GetEnv(java, (void **)&env, JNI_VERSION_1_6) != JNI_OK) return JNI_ERR;
    jclass found = (*env)->FindClass(env, "com/crowdersoup/vtodo/Orders");
    if (!found) return JNI_ERR;
    orders = (*env)->NewGlobalRef(env, found);
    take = (*env)->GetStaticMethodID(env, found, "take", "([B)V");
    if (!orders || !take) return JNI_ERR;
    jclass quiet = (*env)->FindClass(env, "com/crowdersoup/vtodo/Quiet");
    const JNINativeMethod methods[] = {
        {"open", "()J", (void *)quiet_open},
        {"close", "(J)V", (void *)quiet_close},
        {"hear", "(JI[B)V", (void *)quiet_hear},
    };
    if (!quiet || (*env)->RegisterNatives(env, quiet, methods, 3) != JNI_OK) return JNI_ERR;
    return JNI_VERSION_1_6;
}

void vtodo_tell(const uint8_t *text, size_t len) {
    JNIEnv *env = NULL;
    if (!java || (*java)->GetEnv(java, (void **)&env, JNI_VERSION_1_6) != JNI_OK) return;
    jbyteArray bytes = (*env)->NewByteArray(env, (jsize)len);
    if (!bytes) return;
    (*env)->SetByteArrayRegion(env, bytes, 0, (jsize)len, (const jbyte *)text);
    (*env)->CallStaticVoidMethod(env, orders, take, bytes);
    (*env)->DeleteLocalRef(env, bytes);
}
