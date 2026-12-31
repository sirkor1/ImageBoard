FROM mcr.microsoft.com/dotnet/sdk:10.0@sha256:20ea3ff66cb468380b277c332b64cf816a385e44179a11f43fbd9385de4b0f60 AS build
WORKDIR /work
COPY src/ src/
RUN dotnet publish src/Api/ImageBoard.Api.csproj -c Release -o /out --no-self-contained

FROM mcr.microsoft.com/dotnet/aspnet:10.0@sha256:482bca7e7729e4a3231f67968b91a9ae167943e8d9f1c9b3e8f4ec0216c3afeb
WORKDIR /app
LABEL io.imageboard.preview="1" io.imageboard.switch="1"
COPY --from=build /out/ .
USER $APP_UID
ENTRYPOINT ["dotnet", "ImageBoard.Api.dll"]
