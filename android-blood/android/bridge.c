// Hands the app's orders to Java: Orders.take(byte[]), on the thread that draws.
#include <jni.h>
#include <stddef.h>
#include <stdint.h>

static JavaVM *java;
static jclass orders;
static jmethodID take;

int32_t vtodo_register(uint64_t vm) {
    JNIEnv *env = NULL;
    java = (JavaVM *)(uintptr_t)vm;
    if ((*java)->GetEnv(java, (void **)&env, JNI_VERSION_1_6) != JNI_OK) return JNI_ERR;
    jclass found = (*env)->FindClass(env, "com/crowdersoup/vtodo/Orders");
    if (!found) return JNI_ERR;
    orders = (*env)->NewGlobalRef(env, found);
    take = (*env)->GetStaticMethodID(env, found, "take", "([B)V");
    (*env)->DeleteLocalRef(env, found);
    return orders && take ? JNI_VERSION_1_6 : JNI_ERR;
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
