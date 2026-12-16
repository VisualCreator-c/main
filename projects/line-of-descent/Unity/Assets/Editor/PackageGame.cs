using UnityEngine;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEditor.Build.Reporting;
using UnityEditor.Build;
using System.IO;
using UnityEngine.Rendering;

public static class PackageGame {
    public static void Build() {
        PlayerSettings.companyName="DescentLine";
        PlayerSettings.productName="Линия спуска";
        PlayerSettings.bundleVersion="2.3";
        PlayerSettings.SetApplicationIdentifier(NamedBuildTarget.Standalone,"com.descentline.alpine");
        PlayerSettings.SetScriptingBackend(NamedBuildTarget.Standalone,ScriptingImplementation.Mono2x);
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneWindows64,false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneWindows64,new[]{GraphicsDeviceType.Direct3D11});
        PlayerSettings.defaultScreenWidth=1440;
        PlayerSettings.defaultScreenHeight=810;
        PlayerSettings.fullScreenMode=FullScreenMode.Windowed;
        PlayerSettings.resizableWindow=true;
        PlayerSettings.runInBackground=false;
        PlayerSettings.SplashScreen.show=false;
        foreach(string surfaceName in new[]{"snow_02","rock_01"})foreach(string channel in new[]{"Diffuse","nor_gl","AO"}){
            var import=(TextureImporter)AssetImporter.GetAtPath("Assets/Resources/"+surfaceName+"_"+channel+".jpg");
            if(import==null)throw new FileNotFoundException(surfaceName+channel);
            if(import.anisoLevel==16&&import.textureCompression==TextureImporterCompression.CompressedHQ)continue;
            import.sRGBTexture=channel=="Diffuse";
            import.mipmapEnabled=true;
            import.filterMode=FilterMode.Trilinear;
            import.wrapMode=TextureWrapMode.Repeat;
            import.anisoLevel=16;
            import.textureCompression=TextureImporterCompression.CompressedHQ;
            import.SaveAndReimport();
        }
        var appIcon=AssetDatabase.LoadAssetAtPath<Texture2D>("Assets/icon.png");
        if(appIcon) PlayerSettings.SetIcons(NamedBuildTarget.Unknown,new[]{appIcon},IconKind.Any);
        if(!File.Exists("Assets/Resources/Default.mat"))
            AssetDatabase.CreateAsset(new Material(Shader.Find("Standard")),"Assets/Resources/Default.mat");
        if(!File.Exists("Assets/Resources/AlpineSurface.mat")){
            var surface=new Material(Shader.Find("DescentLine/Alpine"));
            surface.enableInstancing=true;
            AssetDatabase.CreateAsset(surface,"Assets/Resources/AlpineSurface.mat");
        }
        var scene=EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,NewSceneMode.Single);
        var sun=new GameObject("Sun").AddComponent<Light>();
        sun.type=LightType.Directional;
        sun.shadows=LightShadows.Soft;
        RenderSettings.sun=sun;
        EditorSceneManager.SaveScene(scene,"Assets/Alpine.unity");
        EditorBuildSettings.scenes=new[]{new EditorBuildSettingsScene("Assets/Alpine.unity",true)};
        AssetDatabase.SaveAssets();
        var target=Path.GetFullPath("../Build/DescentLine.exe");
        Directory.CreateDirectory(Path.GetDirectoryName(target));
        BuildReport result=BuildPipeline.BuildPlayer(new[]{"Assets/Alpine.unity"},target,BuildTarget.StandaloneWindows64,BuildOptions.None);
        Debug.Log("DL_RESULT "+result.summary.result+" bytes="+result.summary.totalSize);
        if(result.summary.result!=BuildResult.Succeeded)EditorApplication.Exit(2);
    }
}
