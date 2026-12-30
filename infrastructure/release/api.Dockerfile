FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /work
COPY src/ src/
RUN dotnet publish src/Api/ImageBoard.Api.csproj -c Release -o /out --no-self-contained

FROM mcr.microsoft.com/dotnet/aspnet:10.0
WORKDIR /app
LABEL io.imageboard.preview="1" io.imageboard.switch="1"
COPY --from=build /out/ .
USER $APP_UID
ENTRYPOINT ["dotnet", "ImageBoard.Api.dll"]
