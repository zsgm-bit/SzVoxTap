val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

// 阿里云镜像源：依赖解析全部走阿里云
// 注意：Flutter 插件运行时会自己追加 google()/mavenCentral()，无法移除，但阿里云排在前面优先命中
// 注意：只能写在项目自己的 build.gradle.kts 里，不能用 ~/.gradle/init.gradle
// （init.gradle 会全局生效，与 flutter_tools/gradle 子构建的 FAIL_ON_PROJECT_REPOS 冲突）
allprojects {
    repositories {
        maven { url = uri("https://maven.aliyun.com/repository/google") }
        maven { url = uri("https://maven.aliyun.com/repository/central") }
        maven { url = uri("https://maven.aliyun.com/repository/public") }
    }
}

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
