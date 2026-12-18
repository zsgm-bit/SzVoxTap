# mobile_scanner 依赖的 ML Kit 组件通过反射实例化（MlKitInitProvider ->
# ComponentDiscovery -> Class.forName(...).getDeclaredConstructor().newInstance()）。
# 插件自带规则 `-keep class com.google.mlkit.* { *; }` 只匹配 com.google.mlkit
# 一级包、不含子包，R8 full mode 会删除
# com.google.mlkit.common.internal.CommonComponentRegistrar 等注册器的无参构造，
# 启动时报 NoSuchMethodException -> 条码组件未注册 -> BarcodeScanning.getClient()
# 空指针 -> 扫码页相机报 genericError。这里显式保留整个 ML Kit / 条码链路。
-keep class com.google.mlkit.** { *; }
-keep class com.google.android.gms.internal.mlkit_vision_barcode.** { *; }
-keep class com.google.android.gms.internal.mlkit_vision_barcode_bundled.** { *; }
-keep class com.google.android.libraries.barhopper.** { *; }
-keepclassmembers class * implements com.google.firebase.components.ComponentRegistrar {
    public <init>();
}
