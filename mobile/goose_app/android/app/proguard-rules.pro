# SharedPreferences Android 2.5 uses JNI to call Kotlin suspend methods by
# their original class name and full signature. R8 must preserve those entry
# points, including Continuation parameters, in the installed release APK.
-keep,includedescriptorclasses class io.flutter.plugins.sharedpreferences.** { *; }
# JNI also resolves this type inside the suspend-method signature. Keeping only
# the plugin class leaves Continuation obfuscated and still breaks lookup.
-keep interface kotlin.coroutines.Continuation { *; }
# package:jni also resolves Kotlin runtime coroutine/result helpers by string;
# they are not visible to R8's Java-call graph. Preserve exactly these families.
-keep class kotlin.coroutines.** { *; }
-keep class kotlin.Result { *; }
-keep class kotlin.Result$* { *; }
-keep class kotlin.Unit { *; }
